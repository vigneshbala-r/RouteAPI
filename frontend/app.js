const API_BASE = window.location.origin;

const $ = (id) => document.getElementById(id);

let adminToken = null;

function getKey() {
  return localStorage.getItem("routeapi_key") || "";
}

function authHeaders() {
  return { "X-API-Key": getKey() };
}

async function api(path, options = {}) {
  const response = await fetch(API_BASE + path, options);
  const text = await response.text();
  let body;
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = { raw: text };
  }
  if (!response.ok) {
    const detail = body.detail
      ? typeof body.detail === "string"
        ? body.detail
        : JSON.stringify(body.detail)
      : response.statusText;
    throw new Error(`${response.status}: ${detail}`);
  }
  return body;
}

async function checkHealth() {
  const badge = $("health-badge");
  try {
    await api("/health");
    badge.textContent = "healthy";
    badge.className = "badge badge-ok";
  } catch {
    badge.textContent = "unreachable";
    badge.className = "badge badge-bad";
  }
}

$("save-key").onclick = () => {
  localStorage.setItem("routeapi_key", $("api-key").value.trim());
  loadWallet();
};

$("clear-key").onclick = () => {
  localStorage.removeItem("routeapi_key");
  $("api-key").value = "";
  $("wallet").textContent = "No key saved yet.";
};

async function loadWallet() {
  if (!getKey()) {
    $("wallet").textContent = "No key saved yet.";
    return;
  }
  try {
    const wallet = await api("/gateway/wallet", { headers: authHeaders() });
    $("wallet").textContent =
      `balance: ${wallet.balance} ${wallet.currency}\n` +
      `reserved: ${wallet.reserved_balance}\n` +
      `available: ${wallet.available_balance}`;
  } catch (error) {
    $("wallet").textContent = error.message;
  }
}

$("load-models").onclick = async () => {
  const list = $("models");
  const select = $("model-select");
  list.innerHTML = "";
  select.innerHTML = "";
  try {
    const body = await api("/models", { headers: authHeaders() });
    for (const model of body.data || []) {
      const li = document.createElement("li");
      li.textContent = `${model.name} (${model.display_name}) - in ${model.input_price} / out ${model.output_price}`;
      list.appendChild(li);
      const option = document.createElement("option");
      option.value = model.name;
      option.textContent = model.name;
      select.appendChild(option);
    }
  } catch (error) {
    list.innerHTML = `<li>${error.message}</li>`;
  }
};

$("send").onclick = async () => {
  const output = $("response");
  output.textContent = "Sending...";
  try {
    const body = await api("/gateway/chat", {
      method: "POST",
      headers: { ...authHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({
        model: $("model-select").value,
        messages: [{ role: "user", content: $("prompt").value }],
        max_tokens: 512,
      }),
    });
    const message =
      body.result?.choices?.[0]?.message?.content ?? JSON.stringify(body, null, 2);
    output.textContent =
      `${message}\n\n---\ncost: ${body.cost_inr} INR\nbalance: ${body.wallet_balance}`;
    loadWallet();
  } catch (error) {
    output.textContent = error.message;
  }
};

$("load-usage").onclick = async () => {
  try {
    const usage = await api("/gateway/usage", { headers: authHeaders() });
    $("usage").textContent =
      `requests: ${usage.total_requests} | tokens: ${usage.total_tokens} | cost: ${usage.total_cost_inr} INR`;
  } catch (error) {
    $("usage").textContent = error.message;
  }
};

$("admin-login").onclick = async () => {
  try {
    const login = await api("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: $("admin-email").value,
        password: $("admin-password").value,
      }),
    });
    adminToken = login.access_token;
    $("admin-status").textContent = "Logged in.";
  } catch (error) {
    $("admin-status").textContent = error.message;
  }
};

function adminHeaders() {
  return { Authorization: `Bearer ${adminToken}` };
}

function renderAdminList(items) {
  const list = $("admin-list");
  list.innerHTML = "";
  if (!Array.isArray(items)) {
    items = [items];
  }
  for (const item of items) {
    const li = document.createElement("li");
    li.textContent = JSON.stringify(item);
    list.appendChild(li);
  }
}

$("load-providers").onclick = async () => {
  if (!adminToken) return;
  try {
    const providers = await api("/admin/catalog/providers", {
      headers: adminHeaders(),
    });
    renderAdminList(
      providers.map((p) => `${p.name} | active=${p.is_active} | key=${p.has_api_key}`)
    );
  } catch (error) {
    $("admin-status").textContent = error.message;
  }
};

$("load-billing").onclick = async () => {
  if (!adminToken) return;
  try {
    const summary = await api("/admin/billing/summary/30", {
      headers: adminHeaders(),
    });
    renderAdminList([JSON.stringify(summary, null, 2)]);
  } catch (error) {
    $("admin-status").textContent = error.message;
  }
};

$("api-key").value = getKey();
checkHealth();
loadWallet();
