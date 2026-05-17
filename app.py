from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, make_response
import sqlite3
import os
import json
import base64
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = 'clave_mired_social_god_mode_2026'

UPLOAD_FOLDER = os.path.join('static', 'uploads')
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'mp4', 'webm'}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def get_db_connection():
    conn = sqlite3.connect('red_social.db')
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    
    conn.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT, 
        username TEXT UNIQUE NOT NULL, 
        password TEXT NOT NULL,
        fullname TEXT,
        birthday TEXT,
        bio TEXT,
        pfp_url TEXT,
        last_active TEXT
    )''')
    
    conn.execute('''CREATE TABLE IF NOT EXISTS posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, 
        user_id INTEGER NOT NULL, 
        author TEXT NOT NULL, 
        content TEXT, 
        file_path TEXT,
        file_type TEXT,
        created_timestamp TEXT NOT NULL,
        is_shared INTEGER DEFAULT 0,
        original_author TEXT,
        FOREIGN KEY (user_id) REFERENCES users (id)
    )''')
    
    conn.execute('CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL, user_id INTEGER, author TEXT NOT NULL, content TEXT NOT NULL, FOREIGN KEY (post_id) REFERENCES posts (id))')
    conn.execute('CREATE TABLE IF NOT EXISTS likes (id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL, user_id INTEGER NOT NULL, UNIQUE(post_id, user_id))')
    
    conn.execute('''CREATE TABLE IF NOT EXISTS friendships (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_id INTEGER NOT NULL,
        receiver_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        UNIQUE(sender_id, receiver_id)
    )''')
    
    conn.execute('''CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_id INTEGER NOT NULL,
        receiver_id INTEGER NOT NULL,
        message TEXT,
        file_path TEXT,
        file_type TEXT,
        timestamp TEXT NOT NULL
    )''')
    
    conn.execute('''CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        sender_name TEXT NOT NULL,
        type TEXT NOT NULL, 
        post_id INTEGER,
        is_read INTEGER DEFAULT 0,
        timestamp TEXT NOT NULL
    )''')
    
    conn.execute('''CREATE TABLE IF NOT EXISTS stories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        file_path TEXT NOT NULL,
        file_type TEXT NOT NULL,
        created_at TEXT NOT NULL
    )''')
    
    conn.commit()
    conn.close()

init_db()

def get_file_type(filename):
    ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else ''
    if ext in ['mp4', 'webm']: return 'video'
    if ext in ['png', 'jpg', 'jpeg', 'gif']: return 'image'
    return None

def create_notification(user_id, sender_name, notif_type, post_id=None):
    if user_id and sender_name != session.get('username'):
        conn = get_db_connection()
        timestamp = datetime.now().strftime("%H:%M")
        conn.execute('INSERT INTO notifications (user_id, sender_name, type, post_id, timestamp) VALUES (?, ?, ?, ?, ?)',
                     (user_id, sender_name, notif_type, post_id, timestamp))
        conn.commit()
        conn.close()

# --- PING DE ACTIVIDAD EN LÍNEA ---
@app.route('/api/ping', methods=['POST'])
def user_ping():
    if 'user_id' in session:
        conn = get_db_connection()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute('UPDATE users SET last_active = ? WHERE id = ?', (now_str, session['user_id']))
        conn.commit()
        conn.close()
        return jsonify({'status': 'online'})
    return jsonify({'status': 'offline'}), 403

# --- SUGERENCIAS DE BÚSQUEDA ---
@app.route('/api/search_suggestions')
def search_suggestions():
    if 'user_id' not in session: return jsonify([])
    query = request.args.get('q', '').strip().lower()
    if not query: return jsonify([])
    
    conn = get_db_connection()
    rows = conn.execute('''
        SELECT id, username, fullname, pfp_url FROM users 
        WHERE (username LIKE ? OR fullname LIKE ?) AND id != ? LIMIT 6
    ''', ('%' + query + '%', '%' + query + '%', session['user_id'])).fetchall()
    
    results = []
    for r in rows:
        u_dict = dict(r)
        status_row = conn.execute('''
            SELECT status, sender_id FROM friendships 
            WHERE (sender_id = ? AND receiver_id = ?) OR (sender_id = ? AND receiver_id = ?)
        ''', (session['user_id'], u_dict['id'], u_dict['id'], session['user_id'])).fetchone()
        
        if status_row:
            u_dict['friendship_status'] = status_row['status']
            u_dict['is_sender'] = (status_row['sender_id'] == session['user_id'])
        else:
            u_dict['friendship_status'] = None
            u_dict['is_sender'] = False
        results.append(u_dict)
        
    conn.close()
    return jsonify(results)

# --- ENVIAR SOLICITUD ASÍNCRONA ---
@app.route('/api/send_request/<int:receiver_id>', methods=['POST'])
def send_request_api(receiver_id):
    if 'user_id' not in session: return jsonify({'status': 'error', 'message': 'No login'}), 403
    my_uid = session['user_id']
    if my_uid == receiver_id: return jsonify({'status': 'error', 'message': 'Mismo usuario'}), 400
    
    conn = get_db_connection()
    try:
        conn.execute('INSERT INTO friendships (sender_id, receiver_id, status) VALUES (?, ?, \'pending\')', (my_uid, receiver_id))
        conn.commit()
        create_notification(receiver_id, session['username'], 'solicitud')
        ret = {'status': 'ok', 'friendship_status': 'pending', 'is_sender': True}
    except sqlite3.IntegrityError:
        ret = {'status': 'error', 'message': 'Ya existe una relación o solicitud'}
    finally:
        conn.close()
    return jsonify(ret)

# --- REGISTRO ---
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username').strip().lower()
        password = request.form.get('password')
        fullname = request.form.get('fullname', '').strip()
        birthday = request.form.get('birthday', '')
        bio = request.form.get('bio', '').strip()
        
        if not username or not password:
            flash('Usuario y contraseña obligatorios.')
            return redirect(url_for('register'))
            
        hashed_password = generate_password_hash(password)
        conn = get_db_connection()
        try:
            conn.execute('''INSERT INTO users (username, password, fullname, birthday, bio, pfp_url) 
                            VALUES (?, ?, ?, ?, ?, 'uploads/default_pfp.png')''', (username, hashed_password, fullname, birthday, bio))
            conn.commit()
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('El usuario ya existe.')
        finally:
            conn.close()
    return render_template('register.html')

# --- INICIO DE SESIÓN ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username').strip().lower()
        password = request.form.get('password')
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        conn.close()
        
        if user and check_password_hash(user['password'], password):
            session['user_id'] = user['id']
            session['username'] = user['username']
            
            saved_accounts = request.cookies.get('saved_accounts')
            accounts_list = json.loads(saved_accounts) if saved_accounts else []
            if username not in accounts_list:
                accounts_list.append(username)
                
            response = make_response(redirect(url_for('index')))
            response.set_cookie('saved_accounts', json.dumps(accounts_list), max_age=30*24*60*60)
            return response
        flash('Credenciales incorrectas.')
        
    saved_accounts = request.cookies.get('saved_accounts')
    accounts_list = json.loads(saved_accounts) if saved_accounts else []
    accounts_data = []
    
    if accounts_list:
        conn = get_db_connection()
        for acc in accounts_list:
            row = conn.execute('SELECT username, pfp_url FROM users WHERE username = ?', (acc,)).fetchone()
            if row: accounts_data.append(dict(row))
        conn.close()
        
    return render_template('login.html', accounts_data=accounts_data)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/clear_accounts')
def clear_accounts():
    response = make_response(redirect(url_for('login')))
    response.delete_cookie('saved_accounts')
    return response

# --- MURO PRINCIPAL ---
@app.route('/', methods=['GET', 'POST'])
def index():
    if 'user_id' not in session: return redirect(url_for('login'))
    my_uid = session['user_id']
    conn = get_db_connection()
    
    if request.method == 'POST':
        content = request.form.get('content', '').strip()
        file = request.files.get('media_file')
        file_path, file_type = None, None
        
        if file and allowed_file(file.filename):
            filename = secure_filename(f"{datetime.now().timestamp()}_{file.filename}")
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            file_path = f"uploads/{filename}"
            file_type = get_file_type(filename)

        if content or file_path:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
            conn.execute('''INSERT INTO posts (user_id, author, content, file_path, file_type, created_timestamp) 
                            VALUES (?, ?, ?, ?, ?, ?)''', (my_uid, session['username'], content, file_path, file_type, timestamp))
            conn.commit()
        return redirect(url_for('index'))
        
    posts_rows = conn.execute('SELECT p.*, u.pfp_url as author_pfp FROM posts p JOIN users u ON p.user_id = u.id ORDER BY p.id DESC').fetchall()
    posts = []
    for row in posts_rows:
        post = dict(row)
        post['likes'] = conn.execute('SELECT COUNT(*) FROM likes WHERE post_id = ?', (post['id'],)).fetchone()[0]
        user_liked = conn.execute('SELECT 1 FROM likes WHERE post_id = ? AND user_id = ?', (post['id'], my_uid)).fetchone()
        post['user_liked'] = True if user_liked else False
        post['comments'] = conn.execute('SELECT * FROM comments WHERE post_id = ? ORDER BY id ASC', (post['id'],)).fetchall()
        posts.append(post)
        
    # --- HISTORIAS PRIVADAS EN 24 HORAS ---
    time_limit = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    stories_rows = conn.execute('''
        SELECT s.*, u.username, u.pfp_url 
        FROM stories s 
        JOIN users u ON s.user_id = u.id 
        WHERE s.created_at >= ? AND (
            s.user_id = ? 
            OR s.user_id IN (
                SELECT sender_id FROM friendships WHERE receiver_id = ? AND status = 'accepted'
                UNION
                SELECT receiver_id FROM friendships WHERE sender_id = ? AND status = 'accepted'
            )
        )
        ORDER BY s.id DESC
    ''', (time_limit, my_uid, my_uid, my_uid)).fetchall()
    
    grouped_stories = {}
    for row in stories_rows:
        uid = row['user_id']
        if uid not in grouped_stories:
            grouped_stories[uid] = {
                'username': str(row['username']),
                'pfp_url': str(row['pfp_url']),
                'items': []
            }
        grouped_stories[uid]['items'].append({
            'file': str(row['file_path']), 
            'type': str(row['file_type'])
        })

    stories_list = []
    for uid, data in grouped_stories.items():
        # Pasamos a string JSON y luego codificamos a Base64 para evitar problemas con comillas HTML
        json_str = json.dumps(data['items'])
        b64_encoded = base64.b64encode(json_str.encode('utf-8')).decode('utf-8')
        
        stories_list.append({
            'username': data['username'],
            'pfp_url': data['pfp_url'],
            'items_b64': b64_encoded
        })

    friend_requests = conn.execute('SELECT f.id as request_id, u.id as user_id, u.username, u.fullname, u.pfp_url FROM friendships f JOIN users u ON f.sender_id = u.id WHERE f.receiver_id = ? AND f.status = \'pending\'', (my_uid,)).fetchall()
    friends_rows = conn.execute('SELECT u.id, u.username, u.pfp_url, u.last_active FROM users u JOIN friendships f ON (u.id = f.sender_id OR u.id = f.receiver_id) WHERE (f.sender_id = ? OR f.receiver_id = ?) AND f.status = \'accepted\' AND u.id != ?', (my_uid, my_uid, my_uid)).fetchall()
    
    friends = []
    now = datetime.now()
    for row in friends_rows:
        f = dict(row)
        f['is_online'] = False
        if f['last_active']:
            try:
                la_time = datetime.strptime(f['last_active'], "%Y-%m-%d %H:%M:%S")
                if (now - la_time).total_seconds() < 15:
                    f['is_online'] = True
            except ValueError: pass
        friends.append(f)

    my_info = conn.execute('SELECT pfp_url FROM users WHERE id = ?', (my_uid,)).fetchone()
    notifications = conn.execute('SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 15', (my_uid,)).fetchall()
    unread_notifs = conn.execute('SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0', (my_uid,)).fetchone()[0]

    conn.close()
    return render_template('index.html', posts=posts, friend_requests=friend_requests, friends=friends, my_info=my_info, 
                           stories=stories_list, notifications=notifications, unread_notifs=unread_notifs)

# --- SUBIR HISTORIAS ---
@app.route('/upload_story', methods=['POST'])
def upload_story():
    if 'user_id' not in session: return redirect(url_for('login'))
    file = request.files.get('story_file')
    if file and allowed_file(file.filename):
        filename = secure_filename(f"story_{datetime.now().timestamp()}_{file.filename}")
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        file_path = f"uploads/{filename}"
        file_type = get_file_type(filename)
        
        conn = get_db_connection()
        conn.execute('INSERT INTO stories (user_id, file_path, file_type, created_at) VALUES (?, ?, ?, ?)',
                     (session['user_id'], file_path, file_type, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
        conn.close()
        flash('¡Historia subida con éxito!')
    return redirect(url_for('index'))

@app.route('/api/notifications/read', methods=['POST'])
def read_notifications():
    if 'user_id' in session:
        conn = get_db_connection()
        conn.execute('UPDATE notifications SET is_read = 1 WHERE user_id = ?', (session['user_id'],))
        conn.commit()
        conn.close()
        return jsonify({'status': 'ok'})
    return jsonify({'status': 'error'}), 403

# --- INTERACCIONES ---
@app.route('/like/<int:post_id>', methods=['POST'])
def like_post(post_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    post = conn.execute('SELECT user_id FROM posts WHERE id = ?', (post_id,)).fetchone()
    already_liked = conn.execute('SELECT id FROM likes WHERE post_id = ? AND user_id = ?', (post_id, session['user_id'])).fetchone()
    
    if already_liked:
        conn.execute('DELETE FROM likes WHERE id = ?', (already_liked['id'],))
    else:
        conn.execute('INSERT INTO likes (post_id, user_id) VALUES (?, ?)', (post_id, session['user_id']))
        if post: create_notification(post['user_id'], session['username'], 'like', post_id)
        
    conn.commit()
    conn.close()
    return redirect(url_for('index'))

@app.route('/comment/<int:post_id>', methods=['POST'])
def comment_post(post_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    content = request.form.get('comment_content', '').strip()
    if content:
        conn = get_db_connection()
        post = conn.execute('SELECT user_id FROM posts WHERE id = ?', (post_id,)).fetchone()
        conn.execute('INSERT INTO comments (post_id, user_id, author, content) VALUES (?, ?, ?, ?)', (post_id, session['user_id'], session['username'], content))
        if post: create_notification(post['user_id'], session['username'], 'comentario', post_id)
        conn.commit()
        conn.close()
    return redirect(url_for('index'))

@app.route('/share/<int:post_id>', methods=['POST'])
def share_post(post_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    original_post = conn.execute('SELECT * FROM posts WHERE id = ?', (post_id,)).fetchone()
    if original_post:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        author_display = original_post['original_author'] if original_post['is_shared'] else original_post['author']
        conn.execute('''INSERT INTO posts (user_id, author, content, file_path, file_type, created_timestamp, is_shared, original_author) 
                        VALUES (?, ?, ?, ?, ?, ?, 1, ?)''', (session['user_id'], session['username'], original_post['content'], original_post['file_path'], original_post['file_type'], timestamp, author_display))
        create_notification(original_post['user_id'], session['username'], 'compartido', post_id)
        conn.commit()
    conn.close()
    return redirect(url_for('index'))

# --- CHAT MULTIMEDIA ---
@app.route('/send_message', methods=['POST'])
def send_message():
    if 'user_id' not in session: return jsonify({'status': 'error'}), 403
    receiver_id = request.form.get('receiver_id')
    message_text = request.form.get('message', '').strip()
    file = request.files.get('chat_file')
    
    file_path, file_type = None, None
    if file and allowed_file(file.filename):
        filename = secure_filename(f"chat_{datetime.now().timestamp()}_{file.filename}")
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        file_path = f"uploads/{filename}"
        file_type = get_file_type(filename)

    if receiver_id and (message_text or file_path):
        timestamp = datetime.now().strftime("%H:%M")
        conn = get_db_connection()
        conn.execute('INSERT INTO messages (sender_id, receiver_id, message, file_path, file_type, timestamp) VALUES (?, ?, ?, ?, ?, ?)',
                     (session['user_id'], receiver_id, message_text, file_path, file_type, timestamp))
        conn.commit()
        conn.close()
        create_notification(receiver_id, session['username'], 'mensaje')
        return jsonify({'status': 'ok'})
    return jsonify({'status': 'error'}), 400

@app.route('/get_messages/<int:friend_id>')
def get_messages(friend_id):
    if 'user_id' not in session: return jsonify([]), 403
    conn = get_db_connection()
    rows = conn.execute('''SELECT * FROM messages WHERE (sender_id = ? AND receiver_id = ?) OR (sender_id = ? AND receiver_id = ?) ORDER BY id ASC''', (session['user_id'], friend_id, friend_id, session['user_id'])).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# --- AJUSTES Y ACCIONES ---
@app.route('/settings', methods=['GET', 'POST'])
def settings():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    if request.method == 'POST':
        fullname = request.form.get('fullname')
        bio = request.form.get('bio')
        file = request.files.get('pfp_file')
        if file and allowed_file(file.filename):
            filename = secure_filename(f"pfp_{session['user_id']}_{file.filename}")
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            conn.execute('UPDATE users SET pfp_url = ? WHERE id = ?', (f"uploads/{filename}", session['user_id']))
        conn.execute('UPDATE users SET fullname = ?, bio = ? WHERE id = ?', (fullname, bio, session['user_id']))
        conn.commit()
        return redirect(url_for('index'))
    user_data = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
    conn.close()
    return render_template('settings.html', user=user_data)

@app.route('/accept_request/<int:request_id>', methods=['POST'])
def accept_request(request_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE friendships SET status = 'accepted' WHERE id = ?", (request_id,))
    conn.commit()
    conn.close()
    return redirect(url_for('index'))

@app.route('/reject_request/<int:request_id>', methods=['POST'])
def reject_request(request_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("DELETE FROM friendships WHERE id = ?", (request_id,))
    conn.commit()
    conn.close()
    return redirect(url_for('index'))

if __name__ == '__main__':
    app.run(debug=True, port=5000)