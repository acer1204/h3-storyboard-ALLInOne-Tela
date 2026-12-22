// Runs before the first paint (classic script): theme of this device, and a message when the
// modules do not start, for example in a browser that is too old.
(function () {
  "use strict";
  var root = document.documentElement;
  try {
    var theme = localStorage.getItem("h3tela.theme");
    if (theme === "light" || theme === "dark") root.setAttribute("data-theme", theme);
  } catch (e) { /* private mode */ }
  setTimeout(function () {
    var boot = document.getElementById("boot");
    if (boot && !root.hasAttribute("data-ready")) {
      boot.textContent = "頁面沒有載入完成。請按 Ctrl+F5 重新整理；如果還是一樣，請改用新版的 Chrome、Edge、Firefox 或 Safari，並確認伺服器視窗仍在執行。";
    }
  }, 12000);
})();
