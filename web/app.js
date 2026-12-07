// Клієнтська частина банкомата: відправляє запити на сервер (server.py) через fetch.

let token = null;          // токен сесії, який повертає сервер після входу
let currentOp = null;      // поточна операція: withdraw / deposit / transfer
let timeoutId = null;
const SESSION_TIMEOUT = 30000; // 30 с бездіяльності — вихід, як у десктопній версії

const $ = (id) => document.getElementById(id);

// ---------- Запит на сервер ----------
async function api(path, method = "GET", body = null) {
  const options = { method, headers: {} };
  if (token) options.headers["Authorization"] = "Bearer " + token;
  if (body) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }

  setBusy(true);
  try {
    const response = await fetch(path, options);
    const data = await response.json();
    if (response.status === 401 && token) {
      showScreen("login");
      token = null;
    }
    if (!response.ok) throw new Error(data.error || "Помилка запиту");
    return data;
  } catch (err) {
    if (err instanceof TypeError) throw new Error("Сервер недоступний. Чи запущено server.py?");
    throw err;
  } finally {
    setBusy(false);
  }
}

// ---------- Інтерфейс ----------
function setStatus(text, type = "info") {
  const el = $("status");
  el.textContent = text;
  el.className = type;
}

function setBusy(busy) {
  document.querySelectorAll("button").forEach((b) => (b.disabled = busy));
  if (busy) setStatus("⏳ Обробка запиту...", "info");
}

function showScreen(name) {
  ["login", "account", "admin"].forEach((s) =>
    $(s + "-screen").classList.toggle("hidden", s !== name)
  );
  $("op-form").classList.add("hidden");
  $("history").classList.add("hidden");
}

function formatMoney(n) {
  return Number(n).toLocaleString("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

// Автоформат номера картки: 1111-2222-3333-4444
function formatCardInput(input) {
  input.addEventListener("input", () => {
    const digits = input.value.replace(/\D/g, "").slice(0, 16);
    input.value = digits.match(/.{1,4}/g)?.join("-") ?? "";
  });
}
["login-card", "op-target", "unblock-card"].forEach((id) => formatCardInput($(id)));

function resetTimeout() {
  clearTimeout(timeoutId);
  if (token) timeoutId = setTimeout(() => logout("Сеанс завершено через бездіяльність"), SESSION_TIMEOUT);
}
["click", "keydown"].forEach((e) => document.addEventListener(e, resetTimeout));

// ---------- Вхід / вихід ----------
$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const data = await api("/api/login", "POST", {
      card: $("login-card").value,
      pin: $("login-pin").value,
    });
    token = data.token;
    $("login-pin").value = "";
    resetTimeout();

    if (data.admin) {
      showScreen("admin");
      await loadAdminStats();
      setStatus("");
    } else {
      $("user-name").textContent = data.name;
      $("user-balance").textContent = formatMoney(data.balance);
      showScreen("account");
      setStatus("Вхід виконано", "ok");
    }
  } catch (err) {
    setStatus(err.message, "err");
  }
});

async function logout(message = "Роботу завершено. Заберіть картку.") {
  if (token) {
    try { await api("/api/logout", "POST"); } catch (_) {}
  }
  token = null;
  clearTimeout(timeoutId);
  $("login-card").value = "";
  showScreen("login");
  setStatus(message, "info");
}
document.querySelectorAll(".logout").forEach((b) => b.addEventListener("click", () => logout()));

// ---------- Реєстрація ----------
$("show-register").addEventListener("click", () => $("register-form").classList.toggle("hidden"));

$("register-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const data = await api("/api/register", "POST", {
      name: $("reg-name").value,
      pin: $("reg-pin").value,
      balance: $("reg-balance").value,
    });
    setStatus(data.message, "ok");
    $("login-card").value = data.card;
    e.target.reset();
    e.target.classList.add("hidden");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// ---------- Операції клієнта ----------
document.querySelectorAll(".actions button").forEach((btn) =>
  btn.addEventListener("click", () => handleAction(btn.dataset.op))
);

async function handleAction(op) {
  $("history").classList.add("hidden");
  $("op-form").classList.add("hidden");

  try {
    if (op === "balance") {
      const data = await api("/api/balance");
      $("user-balance").textContent = formatMoney(data.balance);
      setStatus("Баланс оновлено", "ok");
      return;
    }

    if (op === "history") {
      const data = await api("/api/history");
      const list = $("history");
      list.innerHTML = "";
      if (data.history.length === 0) {
        setStatus("Історія транзакцій порожня", "info");
        return;
      }
      data.history.forEach((item) => {
        const li = document.createElement("li");
        li.textContent = item;
        list.appendChild(li);
      });
      list.classList.remove("hidden");
      setStatus("Останні операції", "info");
      return;
    }

    // withdraw / deposit / transfer — показуємо форму
    currentOp = op;
    $("target-wrap").classList.toggle("hidden", op !== "transfer");
    $("op-target").required = op === "transfer";
    $("op-form").reset();
    $("op-form").classList.remove("hidden");
    (op === "transfer" ? $("op-target") : $("op-amount")).focus();
    setStatus(op === "transfer" ? "Введіть картку отримувача та суму" : "Введіть суму", "info");
  } catch (err) {
    setStatus(err.message, "err");
  }
}

$("op-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = { amount: $("op-amount").value };
  if (currentOp === "transfer") body.target = $("op-target").value;

  try {
    const data = await api("/api/" + currentOp, "POST", body);
    $("user-balance").textContent = formatMoney(data.balance);
    $("op-form").classList.add("hidden");
    setStatus(data.message, "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// ---------- Адміністратор ----------
async function loadAdminStats() {
  const s = await api("/api/admin/stats");
  $("admin-stats").textContent =
    `Клієнтів: ${s.users}\nКапітал: ${formatMoney(s.capital)} UAH\nЗаблоковано: ${s.blocked}`;
}

$("unblock-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const data = await api("/api/admin/unblock", "POST", { card: $("unblock-card").value });
    e.target.reset();
    await loadAdminStats();
    setStatus(data.message, "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});
