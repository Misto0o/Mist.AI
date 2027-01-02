// Sign-in page. The chat page doesn't load this file or Google's script.
const GOOGLE_CLIENT_ID = "431255884556-1cl81eggpgsvnm6mrqrd92lv0ip50dcb.apps.googleusercontent.com";
const byId = id => document.getElementById(id);

function say(text, isError = false) {
    byId("message").textContent = text;
    byId("message").classList.toggle("error", isError);
}

function show(email) {
    byId("signed-in").hidden = !email;
    byId("signed-out").hidden = Boolean(email);
    byId("email").textContent = email || "";
    if (!email) loadGoogleButton();
}

let googleRequested = false;

function loadGoogleButton() {
    if (googleRequested) return;
    googleRequested = true;
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.onload = () => {
        google.accounts.id.initialize({ client_id: GOOGLE_CLIENT_ID, callback: signIn });
        google.accounts.id.renderButton(byId("google-button"), { theme: "outline", size: "large", width: 280 });
    };
    script.onerror = () => say(
        "Google's sign-in button didn't load. Check your connection or ad blocker, then reload this page. " +
        "You can keep chatting without an account.", true);
    document.head.appendChild(script);
}

function post(path, body) {
    return fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
        signal: AbortSignal.timeout(20000),
    });
}

async function signIn({ credential }) {
    say("Signing you in…");
    try {
        const response = await post("/account/sign-in", { credential });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        window.location.href = "/";
    } catch (error) {
        console.error("Sign-in failed:", error);
        say("Sign-in didn't work. Try again in a minute. You can keep chatting without an account.", true);
    }
}

byId("sign-out").addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
        const response = await post("/account/sign-out");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        try { localStorage.removeItem("mistai-signed-in"); } catch { /* blocked */ }  // tells open chat tabs
        show(null);
        say("You're logged out.");
    } catch (error) {
        console.error("Log out failed:", error);
        say("You're still logged in. Check your connection, then try again.", true);
    } finally {
        button.disabled = false;
    }
});

(async () => {
    try {
        const response = await fetch("/account/me", { signal: AbortSignal.timeout(10000) });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        say("");
        show(data.signed_in ? data.email : null);
    } catch (error) {
        console.error("Account check failed:", error);
        show(null);
        say("Accounts aren't available right now. Try again later. Chat still works without one.", true);
    }
})();
