// Freigabeseite für KI-Apps (OAuth). Eigenständig, damit sie nicht die ganze
// Oberfläche nachladen muss. Die Anfrage selbst steht in der Adresse; der
// Server prüft sie beim Erlauben noch einmal vollständig.

const $ = (id) => document.getElementById(id);

function showError(text) {
  const e = $("oauthError");
  e.textContent = text;
  e.hidden = false;
}

async function post(path, body) {
  const res = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  let data = null;
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) throw new Error((data && (data.detail || data.error_description)) || res.statusText);
  return data;
}

async function decide(allow) {
  const params = Object.fromEntries(new URLSearchParams(location.search));
  try {
    const out = await post("/oauth/authorize", { ...params, decision: allow ? "allow" : "deny" });
    // Bewusst per Skript statt Formular: form-action 'self' würde die
    // Weiterleitung zu claude.ai oder chatgpt.com sonst blockieren.
    location.assign(out.redirect);
  } catch (err) {
    showError(err.message);
  }
}

if ($("allowBtn")) $("allowBtn").onclick = () => decide(true);
if ($("denyBtn")) $("denyBtn").onclick = () => decide(false);

// ------------------------------------------------------------ Anmelden

const b64ToBuf = (s) => {
  const pad = s.replace(/-/g, "+").replace(/_/g, "/");
  const bin = atob(pad + "=".repeat((4 - pad.length % 4) % 4));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
};
const bufToB64 = (buf) =>
  btoa(String.fromCharCode(...new Uint8Array(buf)))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

$("passkeyBtn").onclick = async () => {
  try {
    const options = await post("/api/passkeys/login/start");
    options.challenge = b64ToBuf(options.challenge);
    if (options.allowCredentials) {
      options.allowCredentials = options.allowCredentials.map((c) => ({ ...c, id: b64ToBuf(c.id) }));
    }
    const cred = await navigator.credentials.get({ publicKey: options });
    const r = cred.response;
    await post("/api/passkeys/login/finish", { credential: {
      id: cred.id, rawId: bufToB64(cred.rawId), type: cred.type,
      clientExtensionResults: cred.getClientExtensionResults(),
      response: {
        clientDataJSON: bufToB64(r.clientDataJSON),
        authenticatorData: bufToB64(r.authenticatorData),
        signature: bufToB64(r.signature),
        userHandle: r.userHandle ? bufToB64(r.userHandle) : null,
      },
    }});
    location.reload();
  } catch (err) {
    showError(err.name === "NotAllowedError" ? "Abgebrochen." : err.message);
  }
};

$("pwForm").onsubmit = async (event) => {
  event.preventDefault();
  try {
    await post("/api/auth/login", { username: $("pwUser").value, password: $("pwPass").value });
    location.reload();
  } catch (err) {
    showError(err.message);
  }
};
