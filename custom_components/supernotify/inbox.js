// Home Assistant supplies the authenticated connection. Never keep personal messages in browser storage.
class SupernotifyInbox extends HTMLElement {
  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        :host { display: block; height: 100%; overflow: auto; background: var(--primary-background-color);
          color: var(--primary-text-color); font: 14px/1.5 var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
        header, nav, .actions, .meta, form { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
        header { padding: 0 12px; height: 56px; background: var(--app-header-background-color,var(--primary-color));
          color: var(--app-header-text-color, white); font-size: 20px; }
        main { max-width: 740px; margin: 0 auto; padding: 18px 14px 80px; }
        button, input { color: var(--primary-color); background: transparent; font: inherit; border: 0; border-radius: 20px;
          padding: 9px 14px; min-height: 42px; box-sizing: border-box; cursor: pointer; font-weight: 500; }
        input { width: 100px; color: inherit; border: 1px solid var(--divider-color); }
        button:hover, button[aria-pressed=true] { background: color-mix(in srgb, var(--primary-color) 13%, transparent); }
        button[aria-pressed=true] { font-weight: bold; }
        nav button:last-child { margin-left: auto; }
        article { background: var(--card-background-color); border: 1px solid var(--divider-color);
          border-radius: var(--ha-card-border-radius, 14px); padding: 18px; margin-top: 14px; overflow-wrap: anywhere; }
        h2 { font-size: 18px; line-height: 1.25; margin: 8px 0; }
        p { white-space: pre-wrap; margin: 6px 0 14px; font-size: 16px; }
        .meta, small, #notice { color: var(--secondary-text-color); font-size: 13px; }
        .meta span:last-child { margin-left: auto; }
        .critical { color: var(--error-color); font-weight: bold; }
        .actions { margin: 6px -8px -6px; gap: 0; }
        summary { color: var(--primary-color); cursor: pointer; padding: 10px 4px; }
        form { padding: 8px 0; }
        #notice { text-align: center; padding: 14px 0; }
        @media (max-width: 480px) { button { padding: 9px; } article { padding: 14px; } }
      </style>
      <header><ha-menu-button></ha-menu-button>Supernotify</header>
      <main>
        <nav aria-label="Notifications">
          <button>Inbox</button><button>History</button><button>Refresh</button>
        </nav>
        <section></section><div id="notice" role="status"></div>
      </main>`;
    this.buttons = root.querySelectorAll("nav button");
    this.buttons.forEach((btn, i) => btn.onclick = () => {
      if (i < 2) this.historyMode = i === 1;
      this.refresh();
    });
    this.list = root.querySelector("section");
    this.notice = root.querySelector("#notice");
    this.historyMode = false;
    this.request = 0;
  }

  set hass(value) {
    this.shadowRoot.querySelector("ha-menu-button").hass = value;
    if (value.connection !== this.ha?.connection || value.user?.id !== this.ha?.user?.id) {
      this.disconnect();
      this.ha = value;
      if (this.isConnected) this.connect();
    }
  }

  connectedCallback() { if (this.ha) this.connect(); }
  disconnectedCallback() { this.disconnect(); }

  disconnect() {
    this.request++;
    this.subscription?.then(off => off()).catch(() => {});
    this.subscription = null;
    this.list.replaceChildren();
  }

  connect() {
    this.subscription = this.ha.connection.subscribeEvents(() => this.refresh(), "supernotify_inbox_changed");
    this.subscription.then(() => this.refresh()).catch(() => {
      this.notice.textContent = "Live updates unavailable. Use Refresh to try again.";
      this.refresh();
    });
  }

  async call(service, service_data = {}) {
    const result = await this.ha.callWS({ type: "call_service", domain: "supernotify", service, service_data, return_response: true });
    return result.response;
  }

  async refresh() {
    if (!this.isConnected || !this.ha) return;
    const request = ++this.request;
    this.buttons[0].setAttribute("aria-pressed", !this.historyMode);
    this.buttons[1].setAttribute("aria-pressed", this.historyMode);
    try {
      const { notifications } = this.historyMode
        ? await this.call("get_notification_history")
        : await this.call("get_pending_notifications", { include_snoozed: true });
      if (request !== this.request) return;
      if (!this.historyMode) notifications.sort((a,b) => b.created.localeCompare(a.created));
      this.list.replaceChildren(...notifications.map(item => this.card(item)));
      this.notice.textContent = notifications.length ? "" : this.historyMode ? "No resolved notifications." : "Your inbox is clear.";
    } catch {
      if (request !== this.request) return;
      this.list.replaceChildren();
      this.notice.textContent = "Couldn’t load notifications. Try Refresh.";
    }
  }

  card(item) {
    const card = document.createElement("article");
    const add = (parent, tag, text, cls = "") => {
      const el = document.createElement(tag);
      el.className = cls;
      el.textContent = text;
      parent.append(el);
      return el;
    };
    const format = value => new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    const meta = add(card, "div", "", "meta");
    add(meta, "span", item.person ? "Personal" : "Household");
    add(meta, "span", item.priority, item.priority);
    add(meta, "span", format(item.closed || item.created));
    add(card, "h2", item.title || item.notification_id);
    add(card, "p", item.message);
    if (this.historyMode) {
      add(card, "small", item.status);
      return card;
    }
    const update = async (service, options = {}) => {
      try {
        await this.call(service, { notification_id: item.notification_id, revision: item.revision, ...options });
        await this.refresh();
      } catch {
        this.notice.textContent = "Couldn’t update this notification. Refresh and try again.";
      }
    };
    const sleeping = item.status === "snoozed";
    if (sleeping && item.expires && item.expires <= item.remind_at) {
      add(card, "small", "Snoozed until expiry · " + format(item.expires));
    } else if (item.remind_at) {
      add(card, "small", (sleeping ? "Snoozed until " : "Reminder scheduled for ") + format(item.remind_at));
    } else if (item.read) {
      add(card, "small", "Read");
    }
    const actions = add(card, "div", "", "actions");
    const button = (text, service, options) => add(actions, "button", text).onclick = () => update(service, options);
    button("Acknowledge", "acknowledge_notification");
    if (sleeping) button("Resume", "resume_notification");
    else if (!item.read && !item.clear_on_read) button("Mark read", "mark_notification_read");
    button("Dismiss", "dismiss_notification");
    const details = add(card, "details", "");
    add(details, "summary", "Acknowledge & snooze");
    const seconds = item.default_snooze;
    const label = seconds % 60 ? seconds + " sec" : seconds / 60 + " min";
    add(details, "button", "Default · " + label).onclick = () => update("acknowledge_notification", { snooze: true });
    const form = add(details, "form", "");
    const minutes = add(form, "input", "");
    Object.assign(minutes, { type: "number", min: "1", max: "525600", step: "1", required: true, value: "10" });
    minutes.setAttribute("aria-label", "Custom snooze in minutes");
    add(form, "span", "minutes");
    add(form, "button", "Snooze");
    form.onsubmit = event => {
      event.preventDefault();
      update("acknowledge_notification", { snooze_for: { minutes: minutes.valueAsNumber } });
    };
    return card;
  }
}

if (!customElements.get("supernotify-inbox")) customElements.define("supernotify-inbox", SupernotifyInbox);
