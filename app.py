import os
import sqlite3
import secrets
import time
import random
from datetime import datetime, timezone
from flask import Flask, request, session, redirect, url_for, render_template, g, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash
from flask_wtf import CSRFProtect

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "instance", "bank.db")
SECRET_KEY_PATH = os.path.join(BASE_DIR, "instance", "secret_key.txt")

app = Flask(__name__)

os.makedirs(os.path.join(BASE_DIR, "instance"), exist_ok=True)
if not os.path.exists(SECRET_KEY_PATH):
    with open(SECRET_KEY_PATH, "w") as f:
        f.write(secrets.token_hex(32))
with open(SECRET_KEY_PATH) as f:
    app.secret_key = f.read().strip()

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV") == "production",
    PERMANENT_SESSION_LIFETIME=900,  # 15 min, banking session
)

csrf = CSRFProtect(app)


# ---------- DB helpers ----------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            account_number TEXT UNIQUE NOT NULL,
            account_type TEXT NOT NULL,
            balance_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_account_id INTEGER,
            to_account_id INTEGER,
            amount_cents INTEGER NOT NULL,
            memo TEXT,
            created_at TEXT,
            FOREIGN KEY(from_account_id) REFERENCES accounts(id),
            FOREIGN KEY(to_account_id) REFERENCES accounts(id)
        );

        CREATE TABLE IF NOT EXISTS support_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            subject TEXT,
            message TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            card_number TEXT NOT NULL,
            expiry TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT,
            FOREIGN KEY(account_id) REFERENCES accounts(id)
        );

        CREATE TABLE IF NOT EXISTS beneficiaries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            label TEXT NOT NULL,
            account_number TEXT NOT NULL,
            created_at TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS standing_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_account_id INTEGER NOT NULL,
            to_account_number TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            frequency TEXT NOT NULL,
            memo TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT,
            FOREIGN KEY(from_account_id) REFERENCES accounts(id)
        );
        """
    )
    db.commit()

    # ---------- seed demo customers with realistic history, so the bank doesn't look empty ----------
    cur = db.execute("SELECT COUNT(*) FROM users")
    if cur.fetchone()[0] == 0:
        now = datetime.now(timezone.utc)
        demo_users = [
            ("demo", "demo@securebank.test", "Demo1234!"),
            ("priya_sharma", "priya.sharma@example.com", "Welcome2026!"),
            ("rahul_mehta", "rahul.mehta@example.com", "Welcome2026!"),
        ]
        user_ids = {}
        account_ids = {}
        for username, email, pw in demo_users:
            pw_hash = generate_password_hash(pw)
            cur = db.execute(
                "INSERT INTO users (username, email, password_hash, created_at) VALUES (?,?,?,?)",
                (username, email, pw_hash, now.isoformat()),
            )
            user_ids[username] = cur.lastrowid
            account_ids[username] = {}
            for acc_type, start_balance in (("checking", 245000), ("savings", 890000)):
                acc_num = gen_account_number()
                while db.execute("SELECT id FROM accounts WHERE account_number = ?", (acc_num,)).fetchone():
                    acc_num = gen_account_number()
                cur = db.execute(
                    "INSERT INTO accounts (user_id, account_number, account_type, balance_cents, created_at) VALUES (?,?,?,?,?)",
                    (user_ids[username], acc_num, acc_type, start_balance, now.isoformat()),
                )
                account_ids[username][acc_type] = cur.lastrowid
                # every account gets a debit card
                card_num = "4539 " + " ".join(
                    "".join(str(random.randint(0, 9)) for _ in range(4)) for _ in range(3)
                )
                expiry = f"{random.randint(1,12):02d}/{(now.year + random.randint(2,4)) % 100}"
                db.execute(
                    "INSERT INTO cards (account_id, card_number, expiry, status, created_at) VALUES (?,?,?,?,?)",
                    (cur.lastrowid, card_num, expiry, "active", now.isoformat()),
                )

        # realistic-looking transaction history for the main demo account
        demo_checking = account_ids["demo"]["checking"]
        demo_savings = account_ids["demo"]["savings"]
        priya_checking = account_ids["priya_sharma"]["checking"]
        rahul_checking = account_ids["rahul_mehta"]["checking"]

        sample_txs = [
            (demo_checking, priya_checking, 4500, "Remboursement diner", 12),
            (rahul_checking, demo_checking, 12000, "Loyer partage", 10),
            (demo_checking, demo_savings, 20000, "Epargne mensuelle", 8),
            (demo_checking, rahul_checking, 3200, "Billets concert", 6),
            (priya_checking, demo_checking, 7500, "Remboursement courses", 4),
            (demo_checking, priya_checking, 1800, "Cafe", 2),
        ]
        for from_id, to_id, amount, memo, days_ago in sample_txs:
            tx_date = now.replace(hour=10, minute=0, second=0, microsecond=0)
            tx_date = tx_date.fromtimestamp(tx_date.timestamp() - days_ago * 86400, tz=timezone.utc)
            db.execute(
                "INSERT INTO transactions (from_account_id, to_account_id, amount_cents, memo, created_at) VALUES (?,?,?,?,?)",
                (from_id, to_id, amount, memo, tx_date.isoformat()),
            )

        # a couple of saved beneficiaries for the demo user
        db.execute(
            "INSERT INTO beneficiaries (user_id, label, account_number, created_at) VALUES (?,?,?,?)",
            (user_ids["demo"], "Priya Sharma", db.execute(
                "SELECT account_number FROM accounts WHERE id = ?", (priya_checking,)
            ).fetchone()[0], now.isoformat()),
        )
        db.execute(
            "INSERT INTO beneficiaries (user_id, label, account_number, created_at) VALUES (?,?,?,?)",
            (user_ids["demo"], "Rahul Mehta", db.execute(
                "SELECT account_number FROM accounts WHERE id = ?", (rahul_checking,)
            ).fetchone()[0], now.isoformat()),
        )

        # a standing order (recurring transfer) for the demo user
        db.execute(
            "INSERT INTO standing_orders (from_account_id, to_account_number, amount_cents, frequency, memo, active, created_at) VALUES (?,?,?,?,?,?,?)",
            (demo_checking, db.execute(
                "SELECT account_number FROM accounts WHERE id = ?", (demo_savings,)
            ).fetchone()[0], 15000, "monthly", "Virement epargne automatique", 1, now.isoformat()),
        )

        db.commit()
    db.close()


def gen_account_number():
    return "".join(str(random.randint(0, 9)) for _ in range(10))


# ---------- 5 security headers ----------
@app.after_request
def set_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'self'"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Cache-Control"] = "no-store"
    return response


# ---------- auth helpers ----------
def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def login_required(f):
    from functools import wraps

    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)

    return wrapper


def user_accounts(user_id):
    db = get_db()
    return db.execute(
        "SELECT * FROM accounts WHERE user_id = ? ORDER BY id", (user_id,)
    ).fetchall()


@app.template_filter("mask_card")
def mask_card(card_number):
    digits = card_number.replace(" ", "")
    return f"•••• •••• •••• {digits[-4:]}"


# ---------- rate limiting on login ----------
_login_attempts = {}


def rate_limited(ip, max_attempts=5, window_seconds=60):
    now = time.time()
    attempts = [t for t in _login_attempts.get(ip, []) if now - t < window_seconds]
    _login_attempts[ip] = attempts
    return len(attempts) >= max_attempts


def record_attempt(ip):
    _login_attempts.setdefault(ip, []).append(time.time())


# ---------- routes ----------
@app.route("/")
def index():
    user = current_user()
    if not user:
        return render_template("landing.html")
    accounts = user_accounts(user["id"])
    return render_template("dashboard.html", user=user, accounts=accounts)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()[:50]
        email = request.form.get("email", "").strip()[:120]
        password = request.form.get("password", "")

        if not username or not email or not password:
            flash("Tous les champs sont requis")
            return redirect(url_for("register"))
        if len(password) < 8:
            flash("Le mot de passe doit faire au moins 8 caracteres")
            return redirect(url_for("register"))

        db = get_db()
        existing = db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if existing:
            flash("Nom d'utilisateur deja pris")
            return redirect(url_for("register"))

        pw_hash = generate_password_hash(password)
        now = datetime.now(timezone.utc).isoformat()
        cur = db.execute(
            "INSERT INTO users (username, email, password_hash, created_at) VALUES (?,?,?,?)",
            (username, email, pw_hash, now),
        )
        user_id = cur.lastrowid

        # every new customer gets a checking + savings account, standard onboarding
        for acc_type in ("checking", "savings"):
            acc_num = gen_account_number()
            while db.execute("SELECT id FROM accounts WHERE account_number = ?", (acc_num,)).fetchone():
                acc_num = gen_account_number()
            cur2 = db.execute(
                "INSERT INTO accounts (user_id, account_number, account_type, balance_cents, created_at) VALUES (?,?,?,?,?)",
                (user_id, acc_num, acc_type, 50000, now),  # starter balance $500.00
            )
            card_num = "4539 " + " ".join(
                "".join(str(random.randint(0, 9)) for _ in range(4)) for _ in range(3)
            )
            expiry = f"{random.randint(1,12):02d}/{(datetime.now(timezone.utc).year + random.randint(2,4)) % 100}"
            db.execute(
                "INSERT INTO cards (account_id, card_number, expiry, status, created_at) VALUES (?,?,?,?,?)",
                (cur2.lastrowid, card_num, expiry, "active", now),
            )
        db.commit()

        flash("Compte cree avec succes, connecte-toi")
        return redirect(url_for("login"))
    return render_template("register.html", user=current_user())


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr
        if rate_limited(ip):
            flash("Trop de tentatives, reessaie dans une minute")
            return redirect(url_for("login"))

        username = request.form.get("username", "")
        password = request.form.get("password", "")
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = True
            return redirect(url_for("index"))

        record_attempt(ip)
        flash("Identifiants invalides")
        return redirect(url_for("login"))
    return render_template("login.html", user=current_user())


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/account/<int:account_id>")
@login_required
def account_detail(account_id):
    user = current_user()
    db = get_db()
    account = db.execute(
        "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user["id"])
    ).fetchone()
    if not account:
        abort(404)
    txs = db.execute(
        """SELECT t.*, fa.account_number AS from_number, ta.account_number AS to_number
           FROM transactions t
           LEFT JOIN accounts fa ON t.from_account_id = fa.id
           LEFT JOIN accounts ta ON t.to_account_id = ta.id
           WHERE t.from_account_id = ? OR t.to_account_id = ?
           ORDER BY t.id DESC""",
        (account_id, account_id),
    ).fetchall()
    return render_template("account.html", user=user, account=account, transactions=txs)


@app.route("/transfer", methods=["GET", "POST"])
@login_required
def transfer():
    user = current_user()
    db = get_db()
    accounts = user_accounts(user["id"])

    if request.method == "POST":
        from_id = request.form.get("from_account_id", type=int)
        to_number = request.form.get("to_account_number", "").strip()
        memo = request.form.get("memo", "")[:200]
        amount_str = request.form.get("amount", "")

        from_account = db.execute(
            "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (from_id, user["id"])
        ).fetchone()
        if not from_account:
            flash("Compte source invalide")
            return redirect(url_for("transfer"))

        to_account = db.execute(
            "SELECT * FROM accounts WHERE account_number = ?", (to_number,)
        ).fetchone()
        if not to_account:
            flash("Compte destinataire introuvable")
            return redirect(url_for("transfer"))

        if to_account["id"] == from_account["id"]:
            flash("Impossible de transferer vers le meme compte")
            return redirect(url_for("transfer"))

        try:
            amount_cents = round(float(amount_str) * 100)
        except (ValueError, TypeError):
            flash("Montant invalide")
            return redirect(url_for("transfer"))

        if amount_cents <= 0:
            flash("Le montant doit etre positif")
            return redirect(url_for("transfer"))

        if amount_cents > from_account["balance_cents"]:
            flash("Solde insuffisant")
            return redirect(url_for("transfer"))

        now = datetime.now(timezone.utc).isoformat()
        try:
            db.execute("BEGIN")
            db.execute(
                "UPDATE accounts SET balance_cents = balance_cents - ? WHERE id = ?",
                (amount_cents, from_account["id"]),
            )
            db.execute(
                "UPDATE accounts SET balance_cents = balance_cents + ? WHERE id = ?",
                (amount_cents, to_account["id"]),
            )
            db.execute(
                "INSERT INTO transactions (from_account_id, to_account_id, amount_cents, memo, created_at) VALUES (?,?,?,?,?)",
                (from_account["id"], to_account["id"], amount_cents, memo, now),
            )
            db.commit()
        except Exception:
            db.rollback()
            flash("Erreur lors du transfert, reessaie")
            return redirect(url_for("transfer"))

        flash(f"Transfert de {amount_cents/100:.2f} EUR effectue")
        return redirect(url_for("index"))

    return render_template("transfer.html", user=user, accounts=accounts)


@app.route("/support", methods=["GET", "POST"])
@login_required
def support():
    user = current_user()
    if request.method == "POST":
        subject = request.form.get("subject", "")[:150]
        message = request.form.get("message", "")[:2000]
        db = get_db()
        db.execute(
            "INSERT INTO support_messages (user_id, subject, message, created_at) VALUES (?,?,?,?)",
            (user["id"], subject, message, datetime.now(timezone.utc).isoformat()),
        )
        db.commit()
        flash("Message envoye a notre service client")
        return redirect(url_for("support"))
    return render_template("support.html", user=user)


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user = current_user()
    db = get_db()
    if request.method == "POST":
        email = request.form.get("email", "").strip()[:120]
        if email:
            db.execute("UPDATE users SET email = ? WHERE id = ?", (email, user["id"]))
            db.commit()
            flash("Profil mis a jour")
        return redirect(url_for("profile"))
    return render_template("profile.html", user=user)


@app.route("/beneficiaries", methods=["GET", "POST"])
@login_required
def beneficiaries():
    user = current_user()
    db = get_db()
    if request.method == "POST":
        label = request.form.get("label", "").strip()[:80]
        account_number = request.form.get("account_number", "").strip()
        if not label or not account_number:
            flash("Nom et numero de compte requis")
            return redirect(url_for("beneficiaries"))
        target = db.execute(
            "SELECT id FROM accounts WHERE account_number = ?", (account_number,)
        ).fetchone()
        if not target:
            flash("Ce numero de compte n'existe pas")
            return redirect(url_for("beneficiaries"))
        db.execute(
            "INSERT INTO beneficiaries (user_id, label, account_number, created_at) VALUES (?,?,?,?)",
            (user["id"], label, account_number, datetime.now(timezone.utc).isoformat()),
        )
        db.commit()
        flash("Beneficiaire ajoute")
        return redirect(url_for("beneficiaries"))

    items = db.execute(
        "SELECT * FROM beneficiaries WHERE user_id = ? ORDER BY label", (user["id"],)
    ).fetchall()
    return render_template("beneficiaries.html", user=user, beneficiaries=items)


@app.route("/beneficiaries/<int:beneficiary_id>/delete", methods=["POST"])
@login_required
def delete_beneficiary(beneficiary_id):
    user = current_user()
    db = get_db()
    owned = db.execute(
        "SELECT id FROM beneficiaries WHERE id = ? AND user_id = ?", (beneficiary_id, user["id"])
    ).fetchone()
    if not owned:
        abort(404)
    db.execute("DELETE FROM beneficiaries WHERE id = ?", (beneficiary_id,))
    db.commit()
    flash("Beneficiaire supprime")
    return redirect(url_for("beneficiaries"))


@app.route("/cards")
@login_required
def cards():
    user = current_user()
    db = get_db()
    rows = db.execute(
        """SELECT cards.*, accounts.account_type, accounts.account_number
           FROM cards JOIN accounts ON cards.account_id = accounts.id
           WHERE accounts.user_id = ? ORDER BY cards.id""",
        (user["id"],),
    ).fetchall()
    return render_template("cards.html", user=user, cards=rows)


@app.route("/cards/<int:card_id>/toggle", methods=["POST"])
@login_required
def toggle_card(card_id):
    user = current_user()
    db = get_db()
    card = db.execute(
        """SELECT cards.* FROM cards JOIN accounts ON cards.account_id = accounts.id
           WHERE cards.id = ? AND accounts.user_id = ?""",
        (card_id, user["id"]),
    ).fetchone()
    if not card:
        abort(404)
    new_status = "blocked" if card["status"] == "active" else "active"
    db.execute("UPDATE cards SET status = ? WHERE id = ?", (new_status, card_id))
    db.commit()
    flash(f"Carte {'bloquee' if new_status == 'blocked' else 'reactivee'}")
    return redirect(url_for("cards"))


@app.route("/standing-orders", methods=["GET", "POST"])
@login_required
def standing_orders():
    user = current_user()
    db = get_db()
    accounts = user_accounts(user["id"])

    if request.method == "POST":
        from_id = request.form.get("from_account_id", type=int)
        to_number = request.form.get("to_account_number", "").strip()
        frequency = request.form.get("frequency", "monthly")
        memo = request.form.get("memo", "")[:200]
        amount_str = request.form.get("amount", "")

        from_account = db.execute(
            "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (from_id, user["id"])
        ).fetchone()
        if not from_account:
            flash("Compte source invalide")
            return redirect(url_for("standing_orders"))

        target = db.execute(
            "SELECT id FROM accounts WHERE account_number = ?", (to_number,)
        ).fetchone()
        if not target:
            flash("Compte destinataire introuvable")
            return redirect(url_for("standing_orders"))

        try:
            amount_cents = round(float(amount_str) * 100)
        except (ValueError, TypeError):
            flash("Montant invalide")
            return redirect(url_for("standing_orders"))
        if amount_cents <= 0:
            flash("Le montant doit etre positif")
            return redirect(url_for("standing_orders"))
        if frequency not in ("weekly", "monthly"):
            frequency = "monthly"

        db.execute(
            "INSERT INTO standing_orders (from_account_id, to_account_number, amount_cents, frequency, memo, active, created_at) VALUES (?,?,?,?,?,1,?)",
            (from_account["id"], to_number, amount_cents, frequency, memo, datetime.now(timezone.utc).isoformat()),
        )
        db.commit()
        flash("Virement permanent cree")
        return redirect(url_for("standing_orders"))

    rows = db.execute(
        """SELECT standing_orders.*, accounts.account_number AS from_number
           FROM standing_orders JOIN accounts ON standing_orders.from_account_id = accounts.id
           WHERE accounts.user_id = ? ORDER BY standing_orders.id DESC""",
        (user["id"],),
    ).fetchall()
    return render_template("standing_orders.html", user=user, orders=rows, accounts=accounts)


@app.route("/standing-orders/<int:order_id>/cancel", methods=["POST"])
@login_required
def cancel_standing_order(order_id):
    user = current_user()
    db = get_db()
    order = db.execute(
        """SELECT standing_orders.* FROM standing_orders JOIN accounts ON standing_orders.from_account_id = accounts.id
           WHERE standing_orders.id = ? AND accounts.user_id = ?""",
        (order_id, user["id"]),
    ).fetchone()
    if not order:
        abort(404)
    db.execute("UPDATE standing_orders SET active = 0 WHERE id = ?", (order_id,))
    db.commit()
    flash("Virement permanent annule")
    return redirect(url_for("standing_orders"))


@app.route("/account/<int:account_id>/statement.csv")
@login_required
def account_statement(account_id):
    user = current_user()
    db = get_db()
    account = db.execute(
        "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user["id"])
    ).fetchone()
    if not account:
        abort(404)
    txs = db.execute(
        """SELECT t.*, fa.account_number AS from_number, ta.account_number AS to_number
           FROM transactions t
           LEFT JOIN accounts fa ON t.from_account_id = fa.id
           LEFT JOIN accounts ta ON t.to_account_id = ta.id
           WHERE t.from_account_id = ? OR t.to_account_id = ?
           ORDER BY t.id DESC""",
        (account_id, account_id),
    ).fetchall()

    import csv
    import io

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Type", "Contrepartie", "Memo", "Montant EUR"])
    for t in txs:
        if t["to_account_id"] == account_id:
            writer.writerow([t["created_at"][:16], "Credit", t["from_number"], t["memo"], f"{t['amount_cents']/100:.2f}"])
        else:
            writer.writerow([t["created_at"][:16], "Debit", t["to_number"], t["memo"], f"-{t['amount_cents']/100:.2f}"])

    from flask import Response

    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=releve_{account['account_number']}.csv"},
    )


if __name__ == "__main__":
    init_db()
    debug_mode = os.environ.get("FLASK_DEBUG") == "1"
    app.run(host="127.0.0.1", port=5001, debug=debug_mode)
