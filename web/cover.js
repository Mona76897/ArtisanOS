grannySquare(document.getElementById("motif"), { rounds: 5, animate: true });

// If you are already signed in, the buttons take you straight to your shop.
fetch("/auth/me")
  .then((response) => response.json())
  .then((me) => {
    if (!me) return;
    for (const id of ["nav-start", "hero-start", "end-start"]) {
      const link = document.getElementById(id);
      link.textContent = "Go to my shop";
      link.href = "/app";
    }
    for (const id of ["nav-login", "hero-login", "end-login"]) document.getElementById(id).hidden = true;
  })
  .catch(() => {});

// Tell people about the invite and the real limit before they sign up.
fetch("/auth/config")
  .then((response) => response.json())
  .then((config) => {
    document.getElementById("invite-note").hidden = !config.invite_required;
    document.getElementById("limit-text").textContent =
      `Each account gets ${config.ai_per_day} AI requests a day, and ${config.ai_per_minute} a minute, so it stays free to try. ` +
      "Prices, orders, reminders and exports never count.";
  })
  .catch(() => {});
