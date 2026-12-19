const input = document.getElementById("files");
const list = document.getElementById("fileList");
const drop = document.getElementById("dropzone");
if (input && list) {
  const showFiles = files => {
    const valid = Array.from(files);
    list.textContent = valid.length
      ? valid.map(f => `${f.name} (${(f.size / 1024).toFixed(1)} KB)`).join("  •  ")
      : "No files selected yet.";
  };
  input.addEventListener("change", () => showFiles(input.files));
  if (drop) {
    ["dragenter", "dragover"].forEach(event => drop.addEventListener(event, e => {
      e.preventDefault(); drop.classList.add("drag");
    }));
    ["dragleave", "drop"].forEach(event => drop.addEventListener(event, e => {
      e.preventDefault(); drop.classList.remove("drag");
    }));
    drop.addEventListener("drop", e => {
      if (e.dataTransfer && e.dataTransfer.files.length) {
        input.files = e.dataTransfer.files;
        showFiles(input.files);
      }
    });
  }
  document.getElementById("uploadForm")?.addEventListener("submit", e => {
    const files = Array.from(input.files || []);
    if (!files.some(f => f.name.toLowerCase() === "index.html")) {
      e.preventDefault();
      alert("Please include a file named index.html.");
    }
    if (files.some(f => ![".html", ".css", ".js"].includes(f.name.slice(f.name.lastIndexOf(".")).toLowerCase()))) {
      e.preventDefault();
      alert("Only HTML, CSS and JS files are supported.");
    }
  });
}