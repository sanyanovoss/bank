"""
Веб-сервер для банкомата.
Запуск:  python server.py
Відкрити: http://localhost:8000

Віддає сторінку web/index.html і обробляє запити від JavaScript (fetch) на /api/...
Використовує ту саму базу atm_system.db і ту саму логіку BankSystem, що й десктопна версія.
"""
import json
import logging
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from database import Database
from bank_system import BankSystem
from models import DepositTransaction, WithdrawTransaction, TransferTransaction

HOST = "127.0.0.1"
PORT = 8000
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")

ADMIN_CARD = "0000000000000000"
ADMIN_PIN = "0000"

logging.basicConfig(
    filename=os.path.join(BASE_DIR, "atm_system.log"),
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    encoding="utf-8",
)
logger = logging.getLogger("WEB")

db = Database(os.path.join(BASE_DIR, "atm_system.db"))
bank = BankSystem(db)

# ті самі тестові клієнти, що й у main.py
if db.get_user("4444333322221111") is None:
    db.add_user("4444333322221111", "Oleksandr Novoselskiy", "4321", 1783.0)
if db.get_user("7777777777777777") is None:
    db.add_user("7777777777777777", "Dmytro Kudryavtsev", "7777", 100000.0)

# token -> {"card": "...", "admin": bool}
sessions: dict[str, dict] = {}


def find_user(card: str):
    """Шукає користувача як з дефісами, так і без (у базі зустрічаються обидва формати)."""
    clean = card.replace("-", "").replace(" ", "")
    user = db.get_user(clean)
    if user is None and len(clean) == 16:
        user = db.get_user(f"{clean[:4]}-{clean[4:8]}-{clean[8:12]}-{clean[12:]}")
    return user


def parse_amount(data: dict) -> float:
    try:
        return float(str(data.get("amount", "")).replace(",", "."))
    except ValueError:
        raise ValueError("Невірна сума!")


class ApiHandler(BaseHTTPRequestHandler):
    # ---------- допоміжне ----------
    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError:
            raise ValueError("Некоректний JSON")

    def _session(self, admin: bool = False) -> dict:
        auth = self.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ").strip()
        session = sessions.get(token)
        if not session:
            raise PermissionError("Сеанс завершено. Увійдіть знову.")
        if admin and not session["admin"]:
            raise PermissionError("Доступ лише для адміністратора.")
        session["token"] = token
        return session

    def _current_user(self):
        session = self._session()
        if session["admin"]:
            raise PermissionError("Адміністратор не має рахунку.")
        user = db.get_user(session["card"])
        if user is None:
            raise PermissionError("Користувача не знайдено.")
        if user.is_blocked:
            raise PermissionError("Картку заблоковано банком!")
        return user

    def log_message(self, fmt, *args):
        logger.info("%s - %s", self.address_string(), fmt % args)

    # ---------- статика ----------
    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._handle_api("GET")
        if self.path in ("/", "/index.html"):
            return self._serve_file("index.html", "text/html; charset=utf-8")
        if self.path == "/app.js":
            return self._serve_file("app.js", "application/javascript; charset=utf-8")
        if self.path == "/style.css":
            return self._serve_file("style.css", "text/css; charset=utf-8")
        self._send_json(404, {"error": "Не знайдено"})

    def do_POST(self):
        self._handle_api("POST")

    def _serve_file(self, name: str, content_type: str):
        path = os.path.join(WEB_DIR, name)
        if not os.path.isfile(path):
            return self._send_json(404, {"error": f"Файл {name} не знайдено"})
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---------- API ----------
    def _handle_api(self, method: str):
        routes = {
            ("POST", "/api/login"): self.api_login,
            ("POST", "/api/logout"): self.api_logout,
            ("POST", "/api/register"): self.api_register,
            ("GET", "/api/balance"): self.api_balance,
            ("GET", "/api/history"): self.api_history,
            ("POST", "/api/deposit"): self.api_deposit,
            ("POST", "/api/withdraw"): self.api_withdraw,
            ("POST", "/api/transfer"): self.api_transfer,
            ("GET", "/api/admin/stats"): self.api_admin_stats,
            ("POST", "/api/admin/unblock"): self.api_admin_unblock,
        }
        handler = routes.get((method, self.path))
        if handler is None:
            return self._send_json(404, {"error": "Невідомий запит"})
        try:
            data = self._read_json() if method == "POST" else {}
            self._send_json(200, handler(data))
        except PermissionError as e:
            self._send_json(401, {"error": str(e)})
        except ValueError as e:
            self._send_json(400, {"error": str(e)})
        except Exception:
            logger.exception("Помилка сервера")
            self._send_json(500, {"error": "Внутрішня помилка сервера"})

    def api_login(self, data):
        card = str(data.get("card", "")).replace("-", "").replace(" ", "")
        pin = str(data.get("pin", ""))
        if not card or not pin:
            raise ValueError("Введіть номер картки та PIN!")

        token = secrets.token_hex(16)
        if card == ADMIN_CARD and pin == ADMIN_PIN:
            sessions[token] = {"card": ADMIN_CARD, "admin": True}
            logger.info("Вхід адміністратора через веб")
            return {"token": token, "admin": True}

        user = find_user(card)
        if user is None:
            raise ValueError("Картку не знайдено!")
        user = bank.authenticate(user.card_number, pin)
        sessions[token] = {"card": user.card_number, "admin": False}
        logger.info("Вхід через веб: ...%s", user.card_number[-4:])
        return {"token": token, "admin": False, "name": user.name, "balance": user.balance}

    def api_logout(self, data):
        session = self._session()
        sessions.pop(session["token"], None)
        return {"ok": True}

    def api_register(self, data):
        name = str(data.get("name", "")).strip()
        pin = str(data.get("pin", ""))
        balance = float(data.get("balance", 0) or 0)
        card = bank.register_client(name, pin, balance)
        return {"card": card, "message": f"Клієнта створено. Картка: {card}"}

    def api_balance(self, data):
        user = self._current_user()
        return {"name": user.name, "balance": user.balance}

    def api_history(self, data):
        user = self._current_user()
        return {"history": db.get_user_history(user.card_number)}

    def api_deposit(self, data):
        user = self._current_user()
        bank.process_transaction(user, DepositTransaction(parse_amount(data)))
        return {"balance": user.balance, "message": "Рахунок поповнено!"}

    def api_withdraw(self, data):
        user = self._current_user()
        bank.process_transaction(user, WithdrawTransaction(parse_amount(data)))
        return {"balance": user.balance, "message": "Кошти знято!"}

    def api_transfer(self, data):
        user = self._current_user()
        target_card = str(data.get("target", ""))
        target = find_user(target_card)
        if target is None:
            if not bank.is_valid_luhn(target_card):
                raise ValueError("Невірний формат картки!")
            raise ValueError("Отримувача не знайдено!")
        if target.card_number == user.card_number:
            raise ValueError("Не можна переказати на свою ж картку!")
        bank.process_transaction(user, TransferTransaction(parse_amount(data), target))
        return {"balance": user.balance, "message": "Переказ успішний!"}

    def api_admin_stats(self, data):
        self._session(admin=True)
        total_users, total_money, blocked = db.get_all_users_stats()
        return {"users": total_users, "capital": total_money, "blocked": blocked}

    def api_admin_unblock(self, data):
        self._session(admin=True)
        user = find_user(str(data.get("card", "")))
        if user is None:
            raise ValueError("Користувача не знайдено!")
        bank.unblock_user_card(user.card_number)
        return {"message": "Картку розблоковано!"}


def run():
    server = ThreadingHTTPServer((HOST, PORT), ApiHandler)
    print(f"Сервер запущено: http://localhost:{PORT}  (Ctrl+C — зупинити)")
    logger.info("=== Запуск веб-сервера на порту %s ===", PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        logger.info("=== Веб-сервер зупинено ===")


if __name__ == "__main__":
    run()
