const $ = (selector) => document.querySelector(selector);
const params = new URLSearchParams(location.search);
const mode = params.get("mode");
const signup = mode === "signup";
const reset = mode === "reset";

// Only go back to a page on this site, never to an address someone put in the link.
const rawNext = params.get("next") || "/app";
const next = rawNext.startsWith("/") && !rawNext.startsWith("//") ? rawNext : "/app";

grannySquare($("#mini"), { rounds: 3 });

$("#title").textContent = reset ? "Set a new password" : signup ? "Start your shop" : "Welcome back";
$("#sub").textContent = reset
  ? "Enter your email, your recovery key and a new password."
  : signup
    ? "Make an account to price, list and track your work."
    : "Log in to your shop.";
$("#submit").textContent = reset ? "Save new password" : signup ? "Make my account" : "Log in";
$("#password").autocomplete = signup || reset ? "new-password" : "current-password";
$("#pw-hint").hidden = !(signup || reset);
$("#key-field").hidden = !reset;
$("#forgot").parentElement.hidden = signup || reset;
$('label[for="password"]').textContent = reset ? "New password" : "Password";
if (!reset) (signup ? $("#tab-signup") : $("#tab-login")).setAttribute("aria-current", "page");
else $("#mode-nav").hidden = true;
for (const id of ["#tab-login", "#tab-signup"]) {
  const link = $(id);
  if (rawNext !== "/app") link.href += `${link.href.includes("?") ? "&" : "?"}next=${encodeURIComponent(next)}`;
}
document.title = reset ? "New password for Artisan OS" : signup ? "Sign up for Artisan OS" : "Log in to Artisan OS";

const message = $("#message");
const showError = (text) => {
  message.textContent = text;
  message.hidden = false;
};

// Someone already signed in has no need for this page.
fetch("/auth/me")
  .then((r) => r.json())
  .then((me) => {
    if (me) location.replace(next);
  })
  .catch(() => {});

fetch("/auth/config")
  .then((r) => r.json())
  .then((config) => {
    $("#invite-field").hidden = !(signup && config.invite_required);
  })
  .catch(() => {});

$("#show-pw").addEventListener("click", (event) => {
  const field = $("#password");
  const show = field.type === "password";
  field.type = show ? "text" : "password";
  event.currentTarget.textContent = show ? "Hide" : "Show";
  event.currentTarget.setAttribute("aria-pressed", String(show));
});

$("#form").addEventListener("submit", async (event) => {
  event.preventDefault();
  message.hidden = true;
  const email = $("#email").value.trim();
  const password = $("#password").value;
  const recoveryKey = $("#recovery-key").value.trim();
  if (!email || !password) return showError(reset ? "Enter your email and a new password." : "Enter your email and password.");
  if (reset && !recoveryKey) return showError("Enter your recovery key.");

  const button = $("#submit");
  button.disabled = true;
  button.classList.add("busy");
  try {
    const payload = reset
      ? { email, recovery_key: recoveryKey, new_password: password }
      : { email, password, invite: $("#invite").value };
    const response = await fetch(reset ? "/auth/reset" : signup ? "/auth/signup" : "/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (response.ok) {
      if (signup || reset) return showKey((await response.json()).recovery_key);
      location.href = next;
      return;
    }
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : "";
    showError(detail || "That did not work. Check your details and try again.");
  } catch {
    showError("Cannot reach the app. Check your connection and try again.");
  } finally {
    button.disabled = false;
    button.classList.remove("busy");
  }
});

// A new recovery key is shown once, right after signing up or resetting the password.
function showKey(key) {
  $("#form").hidden = true;
  $("#mode-nav").hidden = true;
  $("#title").textContent = reset ? "Password changed" : "Your shop is ready";
  $("#sub").textContent = reset ? "You are signed in. Here is your new recovery key." : "One last thing before you start.";
  $("#key-value").textContent = key;
  $("#key-panel").hidden = false;
  $("#key-copy").addEventListener("click", async (event) => {
    try {
      await navigator.clipboard.writeText(key);
      event.currentTarget.textContent = "Copied";
    } catch {
      event.currentTarget.textContent = "Select the key and copy it";
    }
  });
  $("#key-download").addEventListener("click", () => {
    const text = `Artisan OS recovery key\n${key}\n\nKeep this private. It lets you set a new password if you forget yours.\n`;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    link.download = "artisan-os-recovery-key.txt";
    link.click();
    URL.revokeObjectURL(link.href);
  });
  $("#key-saved").addEventListener("change", (event) => {
    $("#key-continue").disabled = !event.currentTarget.checked;
  });
  $("#key-continue").addEventListener("click", () => {
    location.href = next;
  });
}
