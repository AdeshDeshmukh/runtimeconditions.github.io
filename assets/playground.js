const profilerUrl = "https://runtimeconditions.io/wasm/python/v0.7.0/profiler.js";

const form = document.querySelector("#playground-form");
const sourceInput = document.querySelector("#python-source");
const nameInput = document.querySelector("#profile-name");
const uriInput = document.querySelector("#workload-uri");
const inputs = [sourceInput, nameInput, uriInput];
const button = document.querySelector("#generate-profile");
const status = document.querySelector("#playground-status");
const yaml = document.querySelector("#profile-yaml");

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
      status.textContent = result.error;
    } else {
      yaml.textContent = result.profile;
      status.textContent = "Profile generated.";
    }
  } catch (error) {
    if (loading) {
      profiler?.terminate();
      profiler = undefined;
    }
    const action = loading ? "load the Python profiler" : "generate a profile";
    status.textContent = `Could not ${action}. ${error.message}`;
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
