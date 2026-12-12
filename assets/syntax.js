(() => {
  const escapeHtml = (value) =>
    value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  const classify = (raw) => {
    const trimmed = raw.trimStart();
    if (
      trimmed.startsWith("package ") ||
      trimmed.startsWith("func ") ||
      trimmed.startsWith("//") ||
      raw.includes(":=")
    ) {
      return "go";
    }
    if (
      trimmed.startsWith("cd ") ||
      trimmed.startsWith("kubectl ") ||
      trimmed.startsWith("kratix/scripts/")
    ) {
      return "shell";
    }
    if (
      raw.includes("condition.get(") ||
      raw.includes("redis_request(") ||
      raw.includes("f\"") ||
      trimmed.startsWith("for ")
    ) {
      return "python";
    }
    return "yaml";
  };

  const protectTokens = (raw, rules) => {
    const tokens = [];
    let text = raw;
    rules.forEach(([pattern, tokenClass]) => {
      text = text.replace(pattern, (match) => {
        const placeholder = `@@RC_TOKEN_${tokens.length}@@`;
        tokens.push({
          placeholder,
          html: `<span class="${tokenClass}">${match}</span>`,
        });
        return placeholder;
      });
    });
    return {
      text,
      restore: (value) =>
        tokens.reduce(
          (current, token) => current.replaceAll(token.placeholder, token.html),
          value,
        ),
    };
  };

  const goTokens = /(?<string>\x60[^\x60]*\x60?|"[^"\n]*"?|'[^'\n]*'?)|(?<comment>\/\/[^\n]*|\/\*[\s\S]*?(?:\*\/|$))|(?<keyword>\b(?:package|import|func|type|struct|return|if|else|defer|var|const|nil|for|range)\b)|(?<type>\b(?:string|int|bool|error|map|context|http)\b)|(?<func>\b[A-Za-z_]\w*(?=[ \t]*\())/g;

  function highlightGo(raw) {
    const fragment = document.createDocumentFragment();
    appendTokens(fragment, raw, goTokens);
    return fragment;
  }

  const pythonTokens = /(?<string>"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)|"(?:\\[^\n]|[^"\\\n])*"?|'(?:\\[^\n]|[^'\\\n])*'?)|(?<comment>#[^\n]*)|(?<keyword>\b(?:for|if|else|elif|return|in|def|class|import|from|try|except|continue|None|True|False)\b)|(?<func>\b[A-Za-z_]\w*(?=[ \t]*\())/g;
  const yamlValues = /(?<string>"(?:\\.|[^"\\])*"|'(?:''|[^'])*'|(?:https?|catalog):\/\/[^\s'"]+)|(?<value>\b(?:true|false|null)\b)|(?<comment>(?<!\S)#[^\n]*)/g;
  const yamlKey = /^(\s*(?:-\s+)?)([A-Za-z0-9_.\[\]-]+)(?=:(?:\s|$))/;

  function token(kind, text) {
    const span = document.createElement("span");
    span.className = "tok-" + kind;
    span.textContent = text;
    return span;
  }

  function appendTokens(fragment, raw, pattern) {
    let offset = 0;
    for (const match of raw.matchAll(pattern)) {
      const kind = Object.keys(match.groups).find((group) => match.groups[group] !== undefined);
      fragment.append(raw.slice(offset, match.index), token(kind, match[0]));
      offset = match.index + match[0].length;
    }
    fragment.append(raw.slice(offset));
  }

  function highlightPython(raw) {
    const fragment = document.createDocumentFragment();
    appendTokens(fragment, raw, pythonTokens);
    return fragment;
  }

  function highlightYaml(raw) {
    const fragment = document.createDocumentFragment();
    for (const [index, line] of raw.split("\n").entries()) {
      if (index > 0) fragment.append("\n");
      const key = line.match(yamlKey);
      if (key) fragment.append(key[1], token("key", key[2]));
      appendTokens(fragment, line.slice(key?.[0].length ?? 0), yamlValues);
    }
    return fragment;
  }

  const highlightShell = (raw) => {
    const protectedTokens = protectTokens(escapeHtml(raw), [
      [/(&lt;[^&]+&gt;)/g, "tok-value"],
      [/(\\\s*)$/gm, "tok-comment"],
    ]);
    const highlighted = protectedTokens.text.replace(
      /^(\s*)([A-Za-z0-9_./-]+)/gm,
      '$1<span class="tok-command">$2</span>',
    );
    return protectedTokens.restore(highlighted);
  };

  function render(block, raw, language) {
    block.classList.add(`language-${language}`);
    if (language === "python") block.replaceChildren(highlightPython(raw));
    else if (language === "yaml") block.replaceChildren(highlightYaml(raw));
    else if (language === "go") block.replaceChildren(highlightGo(raw));
    else block.innerHTML = highlightShell(raw);
  }

  window.rcSyntax = { render };
  document.querySelectorAll("pre code").forEach((block) => {
    const raw = block.textContent;
    if (raw) render(block, raw, classify(raw));
  });
})();
