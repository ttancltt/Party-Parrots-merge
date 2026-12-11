import os
import json
import random
import io
import base64
import tempfile
import threading
import subprocess
import sys
from datetime import datetime

try:
    from flask import Flask, render_template, request, jsonify, send_from_directory
    import qrcode
except ModuleNotFoundError as error:
    if error.name not in {"flask", "qrcode", "PIL"}:
        raise
    subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "startup.py")], check=True)
    raise SystemExit

app = Flask(__name__)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
PARROTS_DIR = os.path.join(BASE_DIR, 'parrots', 'hd')
DB_FILE = os.environ.get('DATA_FILE', os.path.join(BASE_DIR, 'db.json'))
DB_LOCK = threading.Lock()
ALL_IDS = list(range(1, 270))


def load_db():
    if not os.path.exists(DB_FILE):
        return {"players": {}}
    with open(DB_FILE, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get('players'), dict):
        raise ValueError(f"Invalid database structure in {DB_FILE}")
    return data


def save_db(data):
    directory = os.path.dirname(DB_FILE) or '.'
    os.makedirs(directory, exist_ok=True)
    temp_file = None

    try:
        with tempfile.NamedTemporaryFile(
            mode='w',
            encoding='utf-8',
            dir=directory,
            prefix='.db-',
            suffix='.tmp',
            delete=False,
        ) as f:
            temp_file = f.name
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_file, DB_FILE)
    finally:
        if temp_file and os.path.exists(temp_file):
            os.unlink(temp_file)


def normalize_phone(phone):
    return "".join(ch for ch in str(phone).strip() if ch.isdigit() or ch == "+")


def sync_player_state(player):
    today = datetime.now().strftime('%Y-%m-%d')
    player.setdefault('acquired', [])
    player.setdefault('total_score', 0)
    player.setdefault('daily_date', today)
    player.setdefault('daily_plays', 0)
    if player.get('daily_date') != today:
        player['daily_date'] = today
        player['daily_plays'] = 0


def build_match_sequence(player, count=10):
    """
    - Con đầu tiên (index 0) là quà tặng của lượt chơi này.
    - Các con tiếp theo (index 1..9) chọn ngẫu nhiên từ 1..269 không trùng trong cùng 1 ván,
      ưu tiên các con chưa có trong player['acquired'] nhưng vẫn có thể gặp lại con đã có.
    """
    acquired_set = set(player.get('acquired', []))
    unseen_pool = [pid for pid in ALL_IDS if pid not in acquired_set]

    if unseen_pool:
        first_id = random.choice(unseen_pool)
    else:
        first_id = random.choice(ALL_IDS)

    seq = [first_id]
    used_in_match = {first_id}

    fresh_candidates = [pid for pid in unseen_pool if pid not in used_in_match]
    fresh_pick = min(6, len(fresh_candidates), count - 1)
    if fresh_pick > 0:
        for pid in random.sample(fresh_candidates, fresh_pick):
            seq.append(pid)
            used_in_match.add(pid)

    remaining_candidates = [pid for pid in ALL_IDS if pid not in used_in_match]
    needed = count - len(seq)
    if needed > 0 and remaining_candidates:
        for pid in random.sample(remaining_candidates, min(needed, len(remaining_candidates))):
            seq.append(pid)
            used_in_match.add(pid)

    tail = seq[1:]
    random.shuffle(tail)
    return [first_id] + tail


def start_match_for_player(player):
    sync_player_state(player)
    if player['daily_plays'] >= 3:
        return None, "You have reached the 3 plays per day limit for this phone number!"

    player['daily_plays'] += 1
    sequence = build_match_sequence(player, 10)
    gift_id = sequence[0]

    if gift_id not in player['acquired']:
        player['acquired'].append(gift_id)

    return {
        "player": {
            "phone": player['phone'],
            "name": player['name'],
            "avatar": player['avatar'],
            "gift_parrot": gift_id,
            "acquired": player['acquired'],
            "total_score": player['total_score'],
            "plays_left": 3 - player['daily_plays']
        },
        "sequence": sequence
    }, None


@app.route('/')
def index():
    game_url = os.environ.get("PUBLIC_URL", request.host_url.rstrip('/'))
    qr = qrcode.make(game_url)
    buf = io.BytesIO()
    qr.save(buf, format='PNG')
    qr_b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
    return render_template('index.html', qr_b64=qr_b64, game_url=game_url)


@app.route('/sprites/<path:filename>')
def serve_sprite(filename):
    return send_from_directory(PARROTS_DIR, filename)


@app.route('/api/account/register', methods=['POST'])
def account_register():
    data = request.json or {}
    phone = normalize_phone(data.get('phone', ''))
    name = str(data.get('name', '')).strip()
    avatar = data.get('avatar', '')

    if not phone or not name or not avatar:
        return jsonify({"error": "Please provide a unique phone number, name, and face photo."}), 400

    with DB_LOCK:
        db = load_db()
        if phone in db['players']:
            return jsonify({"error": "This phone number is already registered. Please use Login instead."}), 409

        today = datetime.now().strftime('%Y-%m-%d')
        db['players'][phone] = {
            "phone": phone,
            "name": name,
            "avatar": avatar,
            "acquired": [],
            "daily_date": today,
            "daily_plays": 0,
            "total_score": 0
        }

        payload, err = start_match_for_player(db['players'][phone])
        save_db(db)
        if err:
            return jsonify({"error": err}), 403

    return jsonify(payload)


@app.route('/api/account/login', methods=['POST'])
def account_login():
    data = request.json or {}
    phone = normalize_phone(data.get('phone', ''))
    name = str(data.get('name', '')).strip()
    avatar = data.get('avatar', '')

    with DB_LOCK:
        db = load_db()
        if phone not in db['players']:
            return jsonify({"error": "No account found with this phone number. Please register first."}), 404

        player = db['players'][phone]
        if name:
            player['name'] = name
        if avatar:
            player['avatar'] = avatar

        payload, err = start_match_for_player(player)
        save_db(db)
        if err:
            return jsonify({"error": err}), 403

    return jsonify(payload)


@app.route('/api/account/update', methods=['POST'])
def account_update():
    data = request.json or {}
    phone = normalize_phone(data.get('phone', ''))
    name = str(data.get('name', '')).strip()
    avatar = data.get('avatar', '')

    if not phone or not name:
        return jsonify({"error": "Phone number and name are required."}), 400

    with DB_LOCK:
        db = load_db()
        if phone not in db['players']:
            return jsonify({"error": "Account not found."}), 404

        player = db['players'][phone]
        player['name'] = name
        if avatar:
            player['avatar'] = avatar
        sync_player_state(player)
        save_db(db)

    return jsonify({
        "player": {
            "phone": player['phone'],
            "name": player['name'],
            "avatar": player['avatar'],
            "acquired": player['acquired'],
            "total_score": player['total_score'],
            "plays_left": max(0, 3 - player['daily_plays'])
        }
    })


@app.route('/api/unlock', methods=['POST'])
def unlock_parrot():
    data = request.json or {}
    phone = normalize_phone(data.get('phone', ''))
    parrot_id = int(data.get('parrot_id'))
    added_score = int(data.get('added_score', 0))

    with DB_LOCK:
        db = load_db()
        if phone not in db['players']:
            return jsonify({"error": "Player not found"}), 404

        player = db['players'][phone]
        sync_player_state(player)

        if parrot_id not in player['acquired']:
            player['acquired'].append(parrot_id)

        player['total_score'] += max(0, added_score)
        save_db(db)

    return jsonify({
        "status": "unlocked",
        "acquired": player['acquired'],
        "total_score": player['total_score']
    })


@app.route('/api/match_complete', methods=['POST'])
def match_complete():
    data = request.json or {}
    phone = normalize_phone(data.get('phone', ''))
    match_sequence = data.get('sequence', [])
    match_score = int(data.get('score', 0))

    with DB_LOCK:
        db = load_db()
        if phone not in db['players']:
            return jsonify({"error": "Player not found"}), 404

        player = db['players'][phone]
        sync_player_state(player)

        player['total_score'] += max(0, match_score)
        for pid in match_sequence:
            pid_int = int(pid)
            if pid_int not in player['acquired']:
                player['acquired'].append(pid_int)

        save_db(db)

    return jsonify({
        "status": "saved",
        "record": {
            "phone": player['phone'],
            "name": player['name'],
            "acquired": player['acquired'],
            "total_score": player['total_score']
        }
    })


@app.route('/api/leaderboard', methods=['GET'])
def leaderboard():
    query = request.args.get('q', '').strip().lower()
    with DB_LOCK:
        db = load_db()
    players_list = []

    for phone, p in db['players'].items():
        if query and query not in p['name'].lower() and query not in phone.lower():
            continue
        acquired = p.get('acquired', [])
        players_list.append({
            "phone": p['phone'],
            "name": p['name'],
            "avatar": p['avatar'],
            "acquired": acquired,
            "total_unlocked": len(acquired),
            "total_score": p.get('total_score', 0)
        })

    players_list.sort(key=lambda x: (x['total_score'], x['total_unlocked']), reverse=True)
    return jsonify({"leaderboard": players_list})


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '5001')))