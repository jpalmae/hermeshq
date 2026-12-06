(function () {
  try {
    var mode = window.localStorage.getItem("hermeshq.publicThemeMode");
    var resolved = "dark";
    if (mode === "light") {
      resolved = "light";
    } else if (mode === "enterprise") {
      resolved = "enterprise";
    } else if (mode === "system") {
      resolved = window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    document.documentElement.dataset.theme = resolved;
    document.documentElement.style.colorScheme = resolved === "light" ? "light" : "dark";
  } catch (_) {
    document.documentElement.dataset.theme = "dark";
    document.documentElement.style.colorScheme = "dark";
  }
})();
