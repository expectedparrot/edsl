// A sandboxed frame cannot read the host's theme or inherit its fonts.
window.addEventListener("message", ({ source, data }) => {
  if (source === parent && data?.type === "ep-preview-theme" && typeof data.dark === "boolean") {
    document.documentElement.classList.toggle("dark", data.dark);
  }
});
