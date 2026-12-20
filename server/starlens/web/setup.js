"use strict";

const byId = (id) => document.getElementById(id);
const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
const endpoint = location.origin + "/mcp";
byId("endpoint").textContent = endpoint;
let messageTimer;
let qrUrl;
let pending = new AbortController();

function notify(text, error = false) {
  clearTimeout(messageTimer);
  const node = byId("message");
  node.textContent = text;
  node.classList.toggle("error", error);
  messageTimer = setTimeout(() => { node.textContent = ""; }, error ? 8000 : 3000);
}

function toggle(id, visible, label) {
  const button = byId(id);
  button.setAttribute("aria-expanded", String(visible));
  button.querySelector("span").textContent = label;
  byId(button.getAttribute("aria-controls")).hidden = !visible;
}

function conceal() {
  pending.abort();
  pending = new AbortController();
  if (byId("scanDialog").open) byId("scanDialog").close();
  if (qrUrl) URL.revokeObjectURL(qrUrl);
  qrUrl = null;
  byId("qr").removeAttribute("src");
  byId("qrButton").setAttribute("aria-expanded", "false");
  for (const field of ["clientId", "clientSecret", "expires"]) byId(field).textContent = "";
  toggle("credentials", false, "Reveal credentials");
}

function select(tab) {
  if (tab.getAttribute("aria-selected") === "true") return;
  conceal();
  for (const t of tabs) {
    const selected = t === tab;
    t.setAttribute("aria-selected", String(selected));
    t.tabIndex = selected ? 0 : -1;
    byId(t.getAttribute("aria-controls")).hidden = !selected;
  }
  tab.focus();
}

tabs.forEach((tab, i) => {
  tab.addEventListener("click", () => select(tab));
  tab.addEventListener("keydown", (event) => {
    const next = {
      ArrowLeft: (i + tabs.length - 1) % tabs.length,
      ArrowRight: (i + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      select(tabs[next]);
    }
  });
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) conceal();
});
window.addEventListener("pagehide", conceal);
byId("manual").addEventListener("toggle", () => {
  if (!byId("manual").open) conceal();
});

async function request(id, action, handle) {
  const button = byId(id);
  const signal = pending.signal;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    const response = await fetch("/setup/" + action, {
      method: "POST",
      headers: { "X-Starlens-Action": "setup" },
      mode: "same-origin",
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal,
    });
    if (!response.ok) {
      const auth = response.status === 401 || response.status === 403;
      notify(auth ? "Sign in as the owner and try again." :
        "This option is unavailable. Use Check setup to see what’s missing.", true);
      return;
    }
    const data = action === "qr" ? await response.blob() : await response.json();
    if (!signal.aborted) handle(data);
  } catch {
    if (!signal.aborted) notify("Couldn’t load setup data. Reload to reconnect or sign in again.", true);
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }
}

function expiration(value) {
  if (!value) return "Expiry unavailable";
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) return "Expiry unavailable";
  const label = when.getTime() <= Date.now() ? "Expired " : "Expires ";
  return label + when.toLocaleString();
}

byId("check").addEventListener("click", async () => {
  byId("status").hidden = true;
  byId("check").textContent = "Checking…";
  await request("check", "check", (data) => {
    const missing = {
      phone: "Configure the phone’s upload credential before pairing.",
      local: "Install the local starlens-mcp command on the inbox host.",
      remote: "Configure Cloudflare Service Auth for the remote MCP endpoint.",
    };
    for (const key of Object.keys(missing)) {
      const row = byId(key + "Status");
      const expires = data[key + "_expires"];
      const expired = expires && new Date(expires).getTime() <= Date.now();
      row.classList.toggle("missing", !data[key] || Boolean(expired));
      if (expired) row.textContent = expiration(expires) + ". Renew this credential.";
      else if (!data[key] && expires) row.textContent = "Check failed. Verify the endpoint and Cloudflare credential.";
      else if (!data[key]) row.textContent = missing[key];
      else row.textContent = key === "local" ? "Command found" : "Connected · " + expiration(expires);
    }
    byId("status").hidden = false;
  });
  byId("check").textContent = "Check setup";
});

byId("hideQr").addEventListener("click", conceal);
byId("scanDialog").addEventListener("cancel", event => {
  event.preventDefault();
  conceal();
});
byId("qrButton").addEventListener("click", () => {
  if (qrUrl) return conceal();
  request("qrButton", "qr", (image) => {
    if (!image.type.startsWith("image/svg+xml")) throw new Error();
    qrUrl = URL.createObjectURL(image);
    byId("qr").src = qrUrl;
    byId("qrButton").setAttribute("aria-expanded", "true");
    byId("scanDialog").showModal();
  });
});
byId("qr").addEventListener("error", () => {
  if (qrUrl) {
    conceal();
    notify("Couldn’t display the pairing code. Reload and try again.", true);
  }
});

function validateRemote(data) {
  if (!data.client_id || !data.client_secret || data.url !== endpoint) throw new Error();
}

function downloadConfig(data, filename) {
  const file = new Blob([JSON.stringify(data)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

byId("phoneFile").addEventListener("click", () => {
  request("phoneFile", "phone", (data) => {
    if (data.starlens !== 1 || data.url !== location.origin || !data.client_id || !data.client_secret)
      throw new Error();
    downloadConfig(data, "starlens-phone.json");
  });
});

byId("remoteFile").addEventListener("click", () => {
  request("remoteFile", "remote", (data) => {
    validateRemote(data);
    downloadConfig(data, "starlens-remote.json");
  });
});

byId("credentials").addEventListener("click", () => {
  if (!byId("values").hidden) return conceal();
  request("credentials", "credentials", (data) => {
    validateRemote(data);
    byId("clientId").textContent = data.client_id;
    byId("clientSecret").textContent = data.client_secret;
    byId("expires").textContent = expiration(data.expires_at);
    toggle("credentials", true, "Hide credentials");
  });
});

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    notify("Copied to clipboard.");
  } catch {
    notify("Clipboard access is unavailable. Select and copy the text manually.", true);
  }
}

for (const btn of document.querySelectorAll("[data-copy]")) {
  btn.addEventListener("click", () => copyText(byId(btn.dataset.copy).textContent));
}
byId("remoteConfig").addEventListener("click", () => {
  if (byId("values").hidden) return;
  const headers = {
    "CF-Access-Client-Id": byId("clientId").textContent,
    "CF-Access-Client-Secret": byId("clientSecret").textContent,
  };
  const config = { mcpServers: { starlens: { type: "http", url: endpoint, headers } } };
  copyText(JSON.stringify(config, null, 2));
});
