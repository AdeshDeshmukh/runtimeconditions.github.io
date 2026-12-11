const profilerUrl = "https://runtimeconditions.io/wasm/python/v0.7.0/profiler.js";

const form = document.querySelector("#playground-form");
const sourceInput = document.querySelector("#python-source");
const nameInput = document.querySelector("#profile-name");
const uriInput = document.querySelector("#workload-uri");
const inputs = [sourceInput, nameInput, uriInput];
const button = document.querySelector("#generate-profile");
const status = document.querySelector("#playground-status");
const alert = document.querySelector("#playground-error");
const yaml = document.querySelector("#profile-yaml");
const sourceCode = document.querySelector("#python-highlight");
const sourceLayer = sourceCode.parentElement;

if (window.rcSyntax && "ResizeObserver" in window) {
  const syncScroll = () => {
    sourceLayer.scrollTop = sourceInput.scrollTop;
    sourceLayer.scrollLeft = sourceInput.scrollLeft;
  };
  const sizeLayer = () => {
    sourceLayer.style.width = sourceInput.clientWidth + "px";
    sourceLayer.style.height = sourceInput.clientHeight + "px";
    syncScroll();
  };
  const highlightSource = () => {
    window.rcSyntax.render(sourceCode, sourceInput.value, "python");
    sizeLayer();
  };

  sourceInput.parentElement.classList.add("is-highlighted");
  sourceInput.addEventListener("input", highlightSource);
  sourceInput.addEventListener("scroll", syncScroll);
  new ResizeObserver(sizeLayer).observe(sourceInput);
  highlightSource();
}

function showError(title, message) {
  status.textContent = "";
  const heading = document.createElement("strong");
  heading.textContent = title;
  const detail = document.createElement("p");
  detail.textContent = message;
  alert.replaceChildren(heading, detail);
}

let profiler;
let generateProfile;
let busy = false;

async function run(submission) {
  busy = true;
  button.setAttribute("aria-disabled", "true");
  for (const input of inputs) input.readOnly = Boolean(submission);
  let loading = !profiler;

  try {
    if (loading) {
      status.textContent = "Loading the Python profiler…";
      const library = await import(profilerUrl);
      generateProfile = library.generateProfile;
      profiler = library.createWorkerProfiler();
      await profiler.ready;
      loading = false;
    }

    if (!submission) {
      status.textContent = "Ready to generate.";
      return;
    }

    status.textContent = "Generating profile…";
    const result = await generateProfile({
      sources: { "app.py": submission.source },
      requirements: [],
      options: { name: submission.name, workloadUri: submission.workloadUri },
      profiler,
    });

    if (result.error) {
      showError("Could not generate a profile", result.error);
    } else {
      if (window.rcSyntax) window.rcSyntax.render(yaml, result.profile, "yaml");
      else yaml.textContent = result.profile;
      status.textContent = "Profile generated.";
    }
  } catch (error) {
    if (loading) {
      profiler?.terminate();
      profiler = undefined;
    }
    const title = loading ? "Could not load the Python profiler" : "Could not generate a profile";
    showError(title, error.message);
  } finally {
    busy = false;
    for (const input of inputs) input.readOnly = false;
    button.removeAttribute("aria-disabled");
    button.disabled = false;
    button.textContent = profiler ? "Generate profile" : "Retry loading profiler";
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (busy) return;

  const source = sourceInput.value;
  const name = nameInput.value.trim();
  const workloadUri = uriInput.value.trim();
  yaml.textContent = "";
  alert.replaceChildren();

  const missing = [
    [source.trim(), sourceInput, "Enter Python source."],
    [name, nameInput, "Enter a profile name."],
    [workloadUri, uriInput, "Enter a workload URI."],
  ].find(([value]) => !value);
  if (missing) {
    const [, input, message] = missing;
    status.textContent = message;
    input.focus();
    return;
  }

  void run({ source, name, workloadUri });
});

form.addEventListener("input", () => {
  if (yaml.textContent) {
    yaml.textContent = "";
    status.textContent = "Generate a profile for your edits.";
  }
});

void run();
