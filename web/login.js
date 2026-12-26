const $ = (selector) => document.querySelector(selector);
const params = new URLSearchParams(location.search);
const signup = params.get("mode") === "signup";

// Only go back to a page on this site, never to an address someone put in the link.
const rawNext = params.get("next") || "/app";
const next = rawNext.startsWith("/") && !rawNext.startsWith("//") ? rawNext : "/app";

grannySquare($("#mini"), { rounds: 3 });

$("#title").textContent = signup ? "Start your shop" : "Welcome back";
$("#sub").textContent = signup ? "Make an account to price, list and track your work." : "Log in to your shop.";
$("#submit").textContent = signup ? "Make my account" : "Log in";
$("#password").autocomplete = signup ? "new-password" : "current-password";
$("#pw-hint").hidden = !signup;
(signup ? $("#tab-signup") : $("#tab-login")).setAttribute("aria-current", "page");
for (const id of ["#tab-login", "#tab-signup"]) {
  const link = $(id);
  if (rawNext !== "/app") link.href += `${link.href.includes("?") ? "&" : "?"}next=${encodeURIComponent(next)}`;
}
document.title = signup ? "Sign up for Artisan OS" : "Log in to Artisan OS";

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
  if (!email || !password) return showError("Enter your email and password.");

  const button = $("#submit");
  button.disabled = true;
  button.classList.add("busy");
  try {
    const response = await fetch(signup ? "/auth/signup" : "/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, invite: $("#invite").value }),
    });
    if (response.ok) {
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
