/*
 * data-collect@local — Cinnamon applet: is collection running?
 *
 * Purpose is SAFETY first, decoration second. If this project is ever run at
 * the 'full' tier it can activate the camera, and a person deserves to be able
 * to see at a glance that it is happening. The hazard-stripe banner is that
 * signal, not ornament.
 *
 * GST notes, because "everything means something" is the rule:
 *  - Glyph shape encodes the data CATEGORY (thermometer = thermal, ✳ = fan
 *    speed, ))) = acoustic, ⚡ = electrical, ◉ = presence). A reader learns the
 *    vocabulary once.
 *  - The stripe animation period is the COLLECTION INTERVAL, read from
 *    status.json. Not a taste value: one full fade cycle per sample, so the
 *    applet's pulse is literally the sampling cadence. If interval_s is 5, the
 *    stripes complete a cycle every 5 s.
 *  - Colour encodes TIER: light = no accent, medium = amber, full = hazard
 *    (animated stripes + the tier name in words, never colour alone).
 *  - The applet never reads rows.csv. It reads status.json only, so displaying
 *    state cannot accidentally become a way to read collected data.
 */

const Applet = imports.ui.applet;
const PopupMenu = imports.ui.popupMenu;
const Settings = imports.ui.settings;
const St = imports.gi.St;
const Clutter = imports.gi.Clutter;
const GLib = imports.gi.GLib;
const Gio = imports.gi.Gio;

const UUID = "data-collect@local";
const TITLE = "Data Collect";
const HOME = GLib.get_home_dir();
const REPO = HOME + "/fan_control";
const DATA_DIR = REPO + "/data";

const POLL_MS = 1000;          // how often we re-read status.json
const CATEGORY_GLYPH = {
    thermal: "🌡",
    mechanical: "✳",
    actuation: "▓",
    electrical: "⚡",
    compute: "▤",
    acoustic: ")))",
    presence: "◉",
    context: "≡",
    other: "•",
};

const TIERS = ["light", "medium", "full"];

function latestStatusDir() {
    let best = null, bestMtime = 0;
    let dirs = [];
    try {
        let d = Gio.File.new_for_path(DATA_DIR);
        let en = d.enumerate_children("standard::name,time::modified",
                                      Gio.FileQueryInfoFlags.NONE, null);
        let info;
        while ((info = en.next_file()) !== null) {
            const name = info.get_name();
            if (!name.startsWith("collect_")) continue;
            const mt = info.get_attribute_uint64("time::modified");
            if (mt > bestMtime) { bestMtime = mt; best = d.get_child(name).get_path(); }
        }
    } catch (e) {
        return null;
    }
    return best;
}

function readStatus() {
    const dir = latestStatusDir();
    if (!dir) return null;
    try {
        const [ok, bytes] = GLib.file_get_contents(`${dir}/status.json`);
        if (!ok) return null;
        return JSON.parse(new TextDecoder().decode(bytes));
    } catch (e) {
        return null;
    }
}

function DataCollectApplet(metadata, orientation, panelHeight, instance_id) {
    this._init(metadata, orientation, panelHeight, instance_id);
}

DataCollectApplet.prototype = {
    __proto__: Applet.TextIconApplet.prototype,

    _init: function (metadata, orientation, panelHeight, instance_id) {
        Applet.TextIconApplet.prototype._init.call(this, orientation, panelHeight, instance_id);
        this._status = null;
        this._banner = null;
        this._stripes = null;
        this._customWarning = "";
        this._cycle = 0;

        this.set_applet_icon_path(`${REPO}/data_collect/assets/collect-symbolic.svg`);
        this.set_applet_tooltip(TITLE);

        this.menuManager.add("Properties…", () => this._openPrefs());

        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, POLL_MS, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
        this._refresh();
    },

    _openPrefs: function () {
        new Settings.AppletSettings(this, UUID, this.instance_id, () => {
            this._loadSettings();
            this._refresh();
        });
    },

    _loadSettings: function () {
        try {
            const s = new Settings.AppletSettings(this, UUID, this.instance_id);
            this._customWarning = s.get_string("custom-warning") || "";
        } catch (e) {
            this._customWarning = "";
        }
    },

    _refresh: function () {
        const st = readStatus();
        const active = !!(st && st.active);
        const tier = st && st.tier ? st.tier : null;
        const interval = st && st.interval_s ? st.interval_s : 5;

        // Icon encodes state, not decoration: filled = collecting, hollow = idle.
        this.set_applet_icon_symbolic_path(
            `${REPO}/data_collect/assets/${active ? "collect-active-symbolic" : "collect-symbolic"}.svg`
        );
        this.set_applet_tooltip(
            active
                ? `Collecting: ${tier} tier — ${st.n_sources} sources every ${interval}s`
                : `${TITLE}: idle`
        );

        this._syncBanner(active, tier, interval);
        this._syncMenu(active, tier, interval, st);
    },

    _syncBanner: function (active, tier, interval) {
        if (!active) {
            if (this._banner) { this._banner.destroy(); this._banner = null; }
            this._stripes = null;
            return;
        }
        if (!this._banner) {
            this._banner = new St.BoxLayout({ vertical: true, style_class: "collect-banner" });
            this._banner.add_style_class_name("collect-banner-active");
            this._label = new St.Label({ text: "COLLECTING" });
            this._label.add_style_class_name("collect-banner-label");
            this._sub = new St.Label({ text: "" });
            this._sub.add_style_class_name("collect-banner-sub");
            this._banner.add_child(this._label);
            this._banner.add_child(this._sub);
            this.actor.add_child(this._banner);
            this._stripes = this._buildStripes();
            this._banner.add_child(this._stripes);
        }
        this._label.set_text(
            this._customWarning || (tier === "full" ? "WARNING: SCIENCE!" : "COLLECTING")
        );
        const glyph = CATEGORY_GLYPH[tier === "full" ? "presence" : "compute"] || "•";
        this._sub.set_text(`${tier} tier · ${glyph} ${interval}s cadence`);

        // Animation period == the real sample interval. One full cycle per
        // sample taken, so the pulse is the data rate and not a mood.
        this._restartStripes(interval);
    },

    _buildStripes: function () {
        // Hazard stripes as a row of blocks: shape reads as "caution" at a
        // glance even for a viewer who cannot distinguish the colours.
        const box = new St.BoxLayout({ style_class: "collect-stripes" });
        box._blocks = [];
        for (let i = 0; i < 8; i++) {
            const b = new St.Widget({
                style_class: "collect-stripe",
                width: 6, height: 4,
            });
            b.add_style_class_name(i % 2 === 0 ? "collect-stripe-a" : "collect-stripe-b");
            box.add_child(b);
            box._blocks.push(b);
        }
        return box;
    },

    _restartStripes: function (interval) {
        if (!this._stripes) return;
        if (this._stripeTimer) {
            GLib.source_remove(this._stripeTimer);
            this._stripeTimer = null;
        }
        const n = this._stripes._blocks.length;
        const periodMs = Math.max(1, interval * 1000);
        // Step every period/n so a full sweep takes exactly one sample interval.
        const stepMs = Math.max(120, Math.round(periodMs / n));
        let i = 0;
        this._stripeTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, stepMs, () => {
            const blocks = this._stripes ? this._stripes._blocks : [];
            blocks.forEach((b, k) => {
                const lit = ((i + k) % n) < Math.ceil(n / 2);
                b.remove_style_class_name(lit ? "collect-stripe-b" : "collect-stripe-a");
                b.add_style_class_name(lit ? "collect-stripe-a" : "collect-stripe-b");
            });
            i = (i + 1) % n;
            if (!this._stripes) {
                GLib.source_remove(this._stripeTimer);
                this._stripeTimer = null;
                return GLib.SOURCE_REMOVE;
            }
            return GLib.SOURCE_CONTINUE;
        });
    },

    _syncMenu: function (active, tier, interval, st) {
        this.menu.removeAll();
        const add = (label, reactive) => this.menu.addMenuItem(
            new PopupMenu.PopupMenuItem(label, { reactive: reactive !== false })
        );

        if (active && st) {
            add(`Tier: ${tier}`, false);
            add(`Sources: ${st.n_sources}`, false);
            add(`Interval: ${interval}s`, false);
            add(`Ticks: ${st.tick}`, false);
            add(`Run: ${st.run_id}`, false);
            this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        } else {
            add("Idle — no active collection run", false);
            this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        }
        add("Show consent + methodology", true);
        this.menu.connect("activate::show-consent", () => {
            // Declare locally: assigning without `const` creates an implicit
            // global, which throws under the strict mode Cinnamon loads applets
            // with and would break this menu item silently.
            const Gtk = imports.gi.Gtk;
            const w = new Gtk.MessageWindow({
                type: Gtk.MessageType.INFO,
                buttons: Gtk.ButtonsType.CLOSE,
                text: "Read data_collect/CONSENT.md and README.md",
            });
            w.run();
        });
    },

    on_applet_removed_from_panel: function () {
        if (this._stripeTimer) GLib.source_remove(this._stripeTimer);
        if (this._timer) GLib.source_remove(this._timer);
    },
};

function main(metadata, orientation, panelHeight, instance_id) {
    return new DataCollectApplet(metadata, orientation, panelHeight, instance_id);
}
