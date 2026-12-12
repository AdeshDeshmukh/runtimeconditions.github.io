const form = document.querySelector("#playground-form");
const nameInput = document.querySelector("#profile-name");
const uriInput = document.querySelector("#workload-uri");
const button = document.querySelector("#generate-profile");
const status = document.querySelector("#playground-status");
const alert = document.querySelector("#playground-error");
const yaml = document.querySelector("#profile-yaml");
const languages = [
  {
    id: "python",
    name: "Python",
    request: (source) => ({ sources: { "app.py": source }, requirements: [] }),
  },
  {
    id: "go",
    name: "Go",
    request: (source) => ({ source, modules: [] }),
  },
];

for (const language of languages) {
  const { id } = language;
  language.tab = document.querySelector("#tab-" + id);
  language.editor = document.querySelector("#editor-" + id);
  language.source = document.querySelector("#" + id + "-source");
  highlightEditor(language.source, document.querySelector("#" + id + "-highlight"), id);
}

function highlightEditor(source, code, language) {
  if (!window.rcSyntax || !("ResizeObserver" in window)) return;
  const layer = code.parentElement;
  const syncScroll = () => {
    layer.scrollTop = source.scrollTop;
    layer.scrollLeft = source.scrollLeft;
  };
  const sizeLayer = () => {
    layer.style.width = source.clientWidth + "px";
    layer.style.height = source.clientHeight + "px";
    syncScroll();
  };
  const render = () => {
    window.rcSyntax.render(code, source.value, language);
    sizeLayer();
  };

  source.parentElement.classList.add("is-highlighted");
  source.addEventListener("input", render);
  source.addEventListener("scroll", syncScroll);
  new ResizeObserver(sizeLayer).observe(source);
  render();
}

function showError(title, message) {
  status.textContent = "";
  const heading = document.createElement("strong");
  heading.textContent = title;
  const detail = document.createElement("p");
  detail.textContent = message;
  alert.replaceChildren(heading, detail);
}

let activeLanguage = languages[0];
let busy = false;

async function run(submission) {
  const language = activeLanguage;
  const inputs = [language.source, nameInput, uriInput];
  busy = true;
  for (const { tab } of languages) tab.setAttribute("aria-disabled", "true");
  button.setAttribute("aria-disabled", "true");
  for (const input of inputs) input.readOnly = Boolean(submission);
  let loading = !language.profiler;

  try {
    if (loading) {
      status.textContent = "Loading the " + language.name + " profiler…";
      const url = "https://runtimeconditions.io/wasm/" + language.id + "/latest/profiler.js";
      const library = await import(url);
      language.generateProfile = library.generateProfile;
      language.profiler = library.createWorkerProfiler();
      await language.profiler.ready;
      loading = false;
    }

    if (!submission) {
      status.textContent = "Ready to generate.";
      return;
    }

    status.textContent = "Generating profile…";
    const result = await language.generateProfile({
      ...language.request(submission.source),
      options: { name: submission.name, workloadUri: submission.workloadUri },
      profiler: language.profiler,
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
      language.profiler?.terminate();
      language.profiler = undefined;
    }
    const title = loading ? "Could not load the " + language.name + " profiler" : "Could not generate a profile";
    showError(title, error.message);
  } finally {
    busy = false;
    for (const { tab } of languages) tab.removeAttribute("aria-disabled");
    for (const input of inputs) input.readOnly = false;
    button.removeAttribute("aria-disabled");
    button.disabled = false;
    button.textContent = language.profiler ? "Generate profile" : "Retry loading profiler";
  }
}

function selectLanguage(language) {
  if (busy || language === activeLanguage) return;

  activeLanguage = language;
  for (const item of languages) {
    const selected = item === language;
    item.tab.setAttribute("aria-selected", String(selected));
    item.tab.tabIndex = selected ? 0 : -1;
    item.editor.hidden = !selected;
    item.source.disabled = !selected;
  }
  yaml.textContent = "";
  alert.replaceChildren();
  void run();
}

for (const [index, language] of languages.entries()) {
  language.tab.addEventListener("click", () => selectLanguage(language));
  language.tab.addEventListener("keydown", (event) => {
    const next = {
      ArrowLeft: (index + languages.length - 1) % languages.length,
      ArrowRight: (index + 1) % languages.length,
      Home: 0,
      End: languages.length - 1,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    if (busy) return;
    selectLanguage(languages[next]);
    languages[next].tab.focus();
  });
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (busy) return;

  const sourceInput = activeLanguage.source;
  const source = sourceInput.value;
  const name = nameInput.value.trim();
  const workloadUri = uriInput.value.trim();
  yaml.textContent = "";
  alert.replaceChildren();

  const missing = [
    [source.trim(), sourceInput, "Enter " + activeLanguage.name + " source."],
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
