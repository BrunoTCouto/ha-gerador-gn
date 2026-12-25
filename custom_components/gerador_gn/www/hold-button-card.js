/* Cartão de botão que só dispara depois de segurar por N segundos (padrão 10).
 * type: custom:gerador-gn-hold-button
 * entity: button.x        entidade apertada no fim (button.press)
 * name, icon, color       color: nome de cor do Home Assistant (green, red...) ou do CSS (#ff0000)
 * warning                 linha fixa de aviso embaixo do nome
 * horizontal              ícone ao lado do nome
 * seconds                 tempo segurando, 1 no mínimo
 * blocked                 lista de {entity, state, text}: botão apagado, e o toque só mostra o texto
 * highlight               lista de {entity, state}: sem nenhuma verdadeira, o ícone fica apagado
 */
const TYPE = "gerador-gn-hold-button";
const SECONDS = 10;
const SLIP = 24; // folga em px para o dedo sair da borda
const STEP = 200; // máximo que uma volta do relógio soma, em ms
const FROZEN = 2000; // página parada por mais que isso: cancela

const TEXTS = {
  pt: {
    hold: "Segure por {s} segundos",
    aria: "{name}: segure por {s} segundos",
    holding: "Segurando…",
    sending: "Enviando…",
    done: "{name}: feito",
    unavailable: "Sem comunicação com a placa",
    blocked: "Agora não dá para usar este botão",
    missing: "Bloqueado: a entidade {name} não existe",
    title: "GN Automação: botão de segurar",
    description: "Só envia o comando depois de segurar, para um toque sem querer não ligar o gerador.",
    entity: "Botão",
    name: "Nome",
    icon: "Ícone",
    color: "Cor",
    seconds: "Segundos segurando",
    warning: "Aviso embaixo do nome",
    horizontal: "Ícone ao lado do nome",
    blocks: "Bloquear quando",
    highlights: "Acender só quando",
    state: "Estado",
    text: "Mensagem ao tocar",
    any: "Entidade",
  },
  en: {
    hold: "Hold for {s} seconds",
    aria: "{name}: hold for {s} seconds",
    holding: "Holding…",
    sending: "Sending…",
    done: "{name}: done",
    unavailable: "No communication with the board",
    blocked: "This button cannot be used right now",
    missing: "Blocked: entity {name} does not exist",
    title: "GN Automação: hold button",
    description: "Only sends the command after a long hold, so a stray tap cannot start the generator.",
    entity: "Button",
    name: "Name",
    icon: "Icon",
    color: "Color",
    seconds: "Seconds to hold",
    warning: "Warning below the name",
    horizontal: "Icon beside the name",
    blocks: "Block when",
    highlights: "Light up only when",
    state: "State",
    text: "Message when tapped",
    any: "Entity",
  },
};

const translate = (language, key, values = {}) => {
  const texts = /^pt/i.test(language || "") ? TEXTS.pt : TEXTS.en;
  return Object.entries(values).reduce((text, [k, v]) => text.replace(`{${k}}`, () => v), texts[key]);
};
// sem aspas no YAML, on e off chegam como verdadeiro e falso
const stateText = (value) => (value === true ? "on" : value === false ? "off" : String(value));
const readRules = (list, option) => {
  if (list === undefined || list === null) return [];
  if (!Array.isArray(list)) throw new Error(`${option}: [{entity, state}]`);
  return list.map((rule) => {
    if (!rule?.entity || rule.state === undefined || rule.state === null || rule.state === "") {
      throw new Error(`${option}: [{entity, state}]`);
    }
    return { ...rule, state: stateText(rule.state) };
  });
};
const cssColor = (color) => {
  if (/^[a-z][a-z-]*$/.test(color)) return `var(--${color}-color, ${color})`;
  return CSS.supports("color", color) ? color : "var(--primary-color)";
};
const pageLanguage = () =>
  document.querySelector("home-assistant")?.hass?.language || document.documentElement.lang || navigator.language;

class HoldButtonCard extends HTMLElement {
  setConfig(config) {
    if (!String(config.entity || "").startsWith("button.")) throw new Error("entity: button.*");
    const seconds = Number(config.seconds ?? SECONDS);
    if (!(seconds >= 1)) throw new Error("seconds: >= 1");
    this._rules = { blocked: readRules(config.blocked, "blocked"), highlight: readRules(config.highlight, "highlight") };
    this._config = config;
    this._ms = seconds * 1000;
    if (this._root) {
      this._build();
      this._update();
    }
  }

  static getStubConfig(hass) {
    const ids = Object.keys(hass.states).filter((id) => id.startsWith("button."));
    return { entity: ids.find((id) => hass.entities?.[id]?.platform === "gerador_gn") || ids[0] || "button." };
  }

  static getConfigForm() {
    const t = (key) => translate(pageLanguage(), key);
    const rule = (extra) => ({
      object: {
        multiple: true,
        label_field: "entity",
        description_field: "state",
        fields: {
          entity: { label: t("any"), required: true, selector: { entity: {} } },
          state: { label: t("state"), required: true, selector: { text: {} } },
          ...extra,
        },
      },
    });
    const labels = { blocked: "blocks", highlight: "highlights" };
    return {
      schema: [
        { name: "entity", required: true, selector: { entity: { domain: "button" } } },
        { name: "name", selector: { text: {} } },
        {
          type: "grid",
          name: "",
          schema: [
            { name: "icon", selector: { icon: {} }, context: { icon_entity: "entity" } },
            { name: "color", selector: { ui_color: {} } },
            { name: "seconds", selector: { number: { min: 1, max: 60, mode: "box" } } },
            { name: "horizontal", selector: { boolean: {} } },
          ],
        },
        { name: "warning", selector: { text: {} } },
        { name: "blocked", selector: rule({ text: { label: t("text"), selector: { text: {} } } }) },
        { name: "highlight", selector: rule({}) },
      ],
      computeLabel: (field) => (field.name ? t(labels[field.name] || field.name) : undefined),
    };
  }

  _t(key, values) {
    return translate(this._hass?.language, key, values);
  }

  _name() {
    const { entity, name } = this._config;
    return name || this._hass?.states[entity]?.attributes?.friendly_name || entity;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._root) this._build();
    this._update();
  }

  connectedCallback() {
    this._hidden = () => document.hidden && this._cancel();
    this._blur = () => this._cancel();
    document.addEventListener("visibilitychange", this._hidden);
    window.addEventListener("blur", this._blur);
  }

  disconnectedCallback() {
    this._cancel();
    document.removeEventListener("visibilitychange", this._hidden);
    window.removeEventListener("blur", this._blur);
  }

  getCardSize() {
    return 2;
  }

  getGridOptions() {
    return { columns: 6, min_columns: 3 };
  }

  _build() {
    this._cancel();
    this._root = this._root || this.attachShadow({ mode: "open" });
    this._root.innerHTML = `
      <style>
        ha-card {
          --cor: var(--state-icon-color);
          position: relative; overflow: hidden; box-sizing: border-box; height: 100%; min-height: 96px;
          display: flex; flex-direction: column; align-items: center; justify-content: center;
          gap: 8px; padding: 12px 8px; cursor: pointer; text-align: center; outline: none;
          user-select: none; -webkit-user-select: none; -webkit-touch-callout: none;
          -webkit-tap-highlight-color: transparent; touch-action: pan-y;
        }
        /* deitado: mesmas medidas do cartão tile do HA */
        ha-card.lado { flex-direction: row; justify-content: flex-start; text-align: start; height: 56px; min-height: 56px; gap: 10px; padding: 0 10px 0 9px; }
        .lado .anel { width: 36px; height: 36px; }
        .lado .miolo { inset: 3px; }
        .lado:not(.segurando) .miolo { background: none; }
        .lado .texto { min-width: 0; }
        .lado .nome { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        ha-card.teclado:focus { box-shadow: 0 0 0 2px var(--cor); }
        ha-card * { pointer-events: none; }
        .anel {
          position: relative; flex: none; width: 48px; height: 48px; border-radius: 50%;
          display: grid; place-items: center;
          background: conic-gradient(var(--cor) var(--p, 0%), transparent 0);
        }
        .miolo {
          position: absolute; inset: 4px; border-radius: 50%; display: grid; place-items: center;
          background: linear-gradient(color-mix(in srgb, var(--cor) 20%, transparent) 0 0),
            var(--ha-card-background, var(--card-background-color, #fff));
          color: var(--cor);
        }
        .conta { display: none; font-size: 18px; font-weight: 600; font-variant-numeric: tabular-nums; }
        .segurando .conta { display: block; }
        .segurando ha-icon { display: none; }
        .nome { font-size: var(--ha-font-size-m, 14px); font-weight: var(--ha-font-weight-medium, 500); line-height: 20px; letter-spacing: 0.1px; color: var(--primary-text-color); }
        /* em pé: duas linhas reservadas, para os ícones vizinhos ficarem na mesma altura */
        ha-card:not(.lado) .nome { min-height: 40px; text-wrap: balance; }
        .aviso { font-size: 12px; line-height: 16px; color: var(--error-color, #db4437); }
        .aviso:empty { display: none; }
        .apagado { --cor: var(--state-inactive-color, #9e9e9e) !important; }
        .fora > * { opacity: 0.4; }
      </style>
      <ha-card role="button" tabindex="0">
        <div class="anel"><div class="miolo"><ha-icon></ha-icon><span class="conta"></span></div></div>
        <div class="texto"><div class="nome"></div><div class="aviso"></div></div>
      </ha-card>`;
    const c = this._config;
    this._card = this._root.querySelector("ha-card");
    this._nome = this._root.querySelector(".nome");
    this._conta = this._root.querySelector(".conta");
    this._card.classList.toggle("lado", !!c.horizontal);
    this._card.style.setProperty("--cor", cssColor(String(c.color || "primary")));
    this._root.querySelector("ha-icon").setAttribute("icon", c.icon || "mdi:gesture-tap-hold");
    this._root.querySelector(".aviso").textContent = c.warning || "";

    const card = this._card;
    card.addEventListener("contextmenu", (e) => e.preventDefault());
    card.addEventListener("pointerdown", (e) => {
      card.classList.remove("teclado");
      if (!e.isPrimary || e.button !== 0) return this._cancel();
      this._start(e.pointerId);
    });
    card.addEventListener("pointermove", (e) => {
      if (this._pointer !== e.pointerId) return;
      if (!(e.buttons & 1)) return this._cancel();
      const r = card.getBoundingClientRect();
      const fora = e.clientX < r.left - SLIP || e.clientX > r.right + SLIP
        || e.clientY < r.top - SLIP || e.clientY > r.bottom + SLIP;
      if (fora) this._cancel();
    });
    for (const nome of ["pointerup", "pointercancel", "lostpointercapture"]) {
      card.addEventListener(nome, () => this._cancel(true));
    }
    // depois de começar a segurar, o dedo tremer não pode virar rolagem da tela
    card.addEventListener("touchmove", (e) => {
      if (this._since && performance.now() - this._since > 300 && e.cancelable) e.preventDefault();
    }, { passive: false });
    card.addEventListener("keydown", (e) => {
      if ((e.key !== " " && e.key !== "Enter") || e.metaKey || e.ctrlKey || e.altKey) {
        // no Mac, com Cmd apertado o aviso de que a tecla foi solta pode não vir
        return this._cancel();
      }
      e.preventDefault();
      card.classList.add("teclado");
      if (!e.repeat) this._start(null);
    });
    card.addEventListener("keyup", () => this._cancel(true));
    card.addEventListener("blur", () => this._cancel());
  }

  _is(rule) {
    return this._hass.states[rule.entity]?.state === rule.state;
  }

  _available() {
    const state = this._hass?.states[this._config.entity]?.state;
    return state !== undefined && state !== "unavailable";
  }

  _blocked() {
    // regra apontando para entidade que não existe bloqueia: pior seria a trava sumir calada
    return this._rules.blocked.find((rule) => !this._hass.states[rule.entity] || this._is(rule));
  }

  _update() {
    const { highlight } = this._rules;
    const off = !this._available() || !!this._blocked();
    const quiet = highlight.length > 0 && !highlight.some((r) => this._is(r));
    this._card.classList.toggle("apagado", !!(off || quiet));
    this._card.classList.toggle("fora", off);
    this._card.setAttribute("aria-disabled", String(off));
    this._card.setAttribute("aria-label", this._t("aria", { name: this._name(), s: this._ms / 1000 }));
    if (!this._since && !this._sending) this._nome.textContent = this._name();
    if (this._since && (!this._available() || this._blocked())) this._cancel();
  }

  _start(pointer) {
    // com o painel em edição, preview é verdadeiro: nada de dar partida ajustando o cartão
    if (this._since || this._sending || this.preview) return;
    if (!this._available()) return this._toast(this._t("unavailable"));
    const rule = this._blocked();
    if (rule) {
      const missing = !this._hass.states[rule.entity];
      return this._toast(missing ? this._t("missing", { name: rule.entity }) : rule.text || this._t("blocked"));
    }
    if (pointer !== null) {
      // sem captura, soltar fora do cartão não chegaria aqui
      try { this._card.setPointerCapture(pointer); } catch (_) { return; }
    }
    this._pointer = pointer;
    this._since = this._last = performance.now();
    this._held = 0;
    this._card.classList.add("segurando");
    this._nome.textContent = this._t("holding");
    this._haptic("light");
    this._tick();
  }

  _tick() {
    if (!this._since) return;
    const now = performance.now();
    const gap = now - this._last;
    if (gap > FROZEN || this.preview) return this._cancel();
    // com a página travada, o aviso de que o dedo saiu ainda está na fila: só vale o tempo visto
    this._held += Math.min(gap, STEP);
    this._last = now;
    const passed = this._held;
    const left = Math.ceil((this._ms - passed) / 1000);
    this._card.style.setProperty("--p", `${Math.min(100, (passed / this._ms) * 100)}%`);
    if (this._conta.textContent !== String(Math.max(left, 1))) this._conta.textContent = Math.max(left, 1);
    if (passed >= this._ms) return this._fire();
    this._timer = setTimeout(() => this._tick(), 50);
  }

  _cancel(released) {
    if (!this._since) return;
    const passed = performance.now() - this._since;
    this._reset();
    if (released && passed < 600) this._toast(this._t("hold", { s: this._ms / 1000 }));
  }

  _reset() {
    clearTimeout(this._timer);
    this._since = this._pointer = undefined;
    if (!this._card) return;
    this._card.classList.remove("segurando");
    this._card.style.removeProperty("--p");
    this._conta.textContent = "";
    this._nome.textContent = this._name();
  }

  async _fire() {
    this._reset();
    this._sending = true;
    this._nome.textContent = this._t("sending");
    this._haptic("heavy");
    try {
      // o próprio HA mostra a mensagem quando a placa ou a integração recusa
      await this._hass.callService("button", "press", { entity_id: this._config.entity });
      this._toast(this._t("done", { name: this._name() }));
      this._haptic("success");
    } catch (_) {
      this._haptic("failure");
    } finally {
      this._sending = false;
      this._nome.textContent = this._name();
    }
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  _haptic(type) {
    window.dispatchEvent(new CustomEvent("haptic", { detail: type }));
  }
}

// o Home Assistant troca window.customElements ao iniciar: registrado antes disso, o cartão some
customElements.whenDefined("home-assistant").then(() => {
  if (customElements.get(TYPE)) return;
  customElements.define(TYPE, HoldButtonCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TYPE,
    name: translate(pageLanguage(), "title"),
    description: translate(pageLanguage(), "description"),
    documentationURL: "https://github.com/BrunoTCouto/ha-gerador-gn#botão-de-segurar",
  });
});
