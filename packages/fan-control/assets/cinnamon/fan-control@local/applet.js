const Applet = imports.ui.applet;
const Gio = imports.gi.Gio;
const GLib = imports.gi.GLib;
const Lang = imports.lang;
const Mainloop = imports.mainloop;
const PopupMenu = imports.ui.popupMenu;
const Main = imports.ui.main;
const Settings = imports.ui.settings;
const St = imports.gi.St;

const UUID = "fan-control@local";
const TITLE = "Fan Control";
const HOME = GLib.get_home_dir();
// Default repository root. The applet is copied out of the tree when
// installed, so the real path is a per-machine setting (repo_path); a hard
// path is wrong everywhere but one, and this checkout has moved more than
// once.
const DEFAULT_REPO_PATH = HOME + "/fan_control";
const DEFAULT_REFRESH = 3;
const DEFAULT_TEMPLATE = "{cpu}°{unit} {rpm1}";
const HEALTH_STYLE = {
    red: "popup-error-menu-item",
    yellow: "popup-warning-menu-item",
    green: "",
    gray: "popup-inactive-menu-item"
};

const TREND_GLYPH = {
    rising: "▲",
    falling: "▼",
    stable: "■",
    unknown: "?"
};

function FanControlApplet(metadata, orientation, panelHeight, instance_id) {
    this._init(metadata, orientation, panelHeight, instance_id);
}

FanControlApplet.prototype = {
    __proto__: Applet.TextIconApplet.prototype,

    _init: function (metadata, orientation, panelHeight, instance_id) {
        Applet.TextIconApplet.prototype._init.call(this, orientation, panelHeight, instance_id);
        try {
            this._refreshId = null;
            this._state = null;
            this._updatingSwitch = false;
            this._reading = false;
            this.menuManager = new PopupMenu.PopupMenuManager(this);
            this.menu = new Applet.AppletPopupMenu(this, orientation);
            this.menuManager.addMenu(this.menu);

            this.settings = new Settings.AppletSettings(this, UUID, instance_id);
            this.settings.bind("unit", "unit", Lang.bind(this, this._onSettingsChanged));
            this.settings.bind("label_template", "label_template", Lang.bind(this, this._onSettingsChanged));
            this.settings.bind("panel_icon", "panel_icon", Lang.bind(this, this._onSettingsChanged));
            this.settings.bind("show_icon", "show_icon", Lang.bind(this, this._onSettingsChanged));
            this.settings.bind("refresh_secs", "refresh_secs", Lang.bind(this, this._restartTimer));
            this.settings.bind("launch_cli", "launch_cli", Lang.bind(this, this._buildMenu));
            this.settings.bind("launch_gui", "launch_gui", Lang.bind(this, this._buildMenu));
            this.settings.bind("show_grind", "show_grind", Lang.bind(this, this._onSettingsChanged));
            this.settings.bind("repo_path", "repo_path", Lang.bind(this, this._onSettingsChanged));

            if (this.unit === undefined) this.unit = "c";
            if (this.label_template === undefined) this.label_template = DEFAULT_TEMPLATE;
            if (this.panel_icon === undefined) this.panel_icon = "sensors-fan-symbolic";
            if (this.show_icon === undefined) this.show_icon = true;
            if (this.refresh_secs === undefined) this.refresh_secs = DEFAULT_REFRESH;
            if (this.show_grind === undefined) this.show_grind = true;
            if (this.repo_path === undefined || this.repo_path === "") this.repo_path = DEFAULT_REPO_PATH;

            this.set_applet_icon_name(this.panel_icon);
            this.set_applet_tooltip(TITLE + " — click for controls");
            this._buildMenu();
            this._refresh();
            this._restartTimer();
        } catch (e) {
            global.logError(UUID + ": init failed: " + e.message);
        }
    },

    _onSettingsChanged: function () {
        if (this.panel_icon)
            this.set_applet_icon_name(this.panel_icon);
        this._buildMenu();
        this._refresh();
    },

    // The repository root, from the per-machine setting.
    _repoRoot: function () {
        return this.repo_path || DEFAULT_REPO_PATH;
    },

    // The directory that has to be on PYTHONPATH for `fan_control` to
    // import: the workspace member, not the repository root.
    _pkgDir: function () {
        return this._repoRoot() + "/packages/fan-control";
    },

    _restartTimer: function () {
        if (this._refreshId) {
            Mainloop.source_remove(this._refreshId);
            this._refreshId = null;
        }
        let secs = this.refresh_secs || DEFAULT_REFRESH;
        if (secs < 1) secs = 1;
        if (secs > 30) secs = 30;
        this._refreshId = Mainloop.timeout_add_seconds(
            secs, Lang.bind(this, this._refreshTick));
    },

    _spawn: function (cmdline) {
        try {
            GLib.spawn_command_line_async(cmdline);
        } catch (e) {
            global.logError(UUID + ": spawn: " + e.message);
        }
    },

    _shellQuote: function (s) {
        return "'" + String(s).replace(/'/g, "'\\''") + "'";
    },

    _panelStateCmd: function () {
        let py = "/usr/bin/python3";
        let tpl = this.label_template || DEFAULT_TEMPLATE;
        let unit = this.unit === "f" ? "f" : "c";
        return "env PYTHONPATH=" + this._shellQuote(this._pkgDir()) + " " +
            py + " -m fan_control.panel_state --unit " + unit +
            " --template " + this._shellQuote(tpl) + " --json";
    },

    _readPanelStateAsync: function (callback) {
        if (this._reading) {
            return;
        }
        this._reading = true;
        try {
            let argv = [
                "/usr/bin/env",
                "PYTHONPATH=" + this._pkgDir(),
                "/usr/bin/python3",
                "-m", "fan_control.panel_state",
                "--unit", (this.unit === "f" ? "f" : "c"),
                "--template", (this.label_template || DEFAULT_TEMPLATE),
                "--json"
            ];
            let proc = Gio.Subprocess.new(
                argv,
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
            );
            proc.communicate_utf8_async(null, null, Lang.bind(this, function (p, res) {
                this._reading = false;
                try {
                    let [ok, stdout, stderr] = p.communicate_utf8_finish(res);
                    if (!ok || !stdout) {
                        callback(null);
                        return;
                    }
                    callback(JSON.parse(stdout));
                } catch (e) {
                    global.logError(UUID + ": panel_state: " + e.message);
                    callback(null);
                }
            }));
        } catch (e) {
            this._reading = false;
            global.logError(UUID + ": panel_state spawn: " + e.message);
            callback(null);
        }
    },

    _meterBox: function (segments, filled) {
        let box = new St.BoxLayout({
            vertical: true,
            style: "spacing: 1px;"
        });
        for (let i = 0; i < segments; i++) {
            let on = i < filled;
            let seg = new St.Widget({
                width: 8,
                height: 3,
                style: on
                    ? "background-color: #7ab8ff; border-radius: 1px;"
                    : "background-color: rgba(128,128,128,0.35); border-radius: 1px;"
            });
            box.add_child(seg);
        }
        return box;
    },

    _healthClass: function (health) {
        return HEALTH_STYLE[health] || "";
    },

    _applyHealthClass: function (labelActor, health) {
        try {
            let classes = ["popup-error-menu-item", "popup-warning-menu-item", "popup-inactive-menu-item"];
            for (let i = 0; i < classes.length; i++)
                labelActor.remove_style_class_name(classes[i]);
            let cls = this._healthClass(health);
            if (cls)
                labelActor.add_style_class_name(cls);
        } catch (e) { /* style optional */ }
    },

    _buildMenu: function () {
        this.menu.removeAll();
        let st = this._state;

        this.headerItem = new PopupMenu.PopupMenuItem(TITLE, { reactive: false });
        this.menu.addMenuItem(this.headerItem);

        this.healthItem = new PopupMenu.PopupMenuItem("Health: …", { reactive: false });
        this.menu.addMenuItem(this.healthItem);

        this.guardItem = new PopupMenu.PopupMenuItem("Guard: …", { reactive: false });
        this.menu.addMenuItem(this.guardItem);

        this.clockItem = new PopupMenu.PopupMenuItem("Clocks: …", { reactive: false });
        this.menu.addMenuItem(this.clockItem);

        this.trendItem = new PopupMenu.PopupMenuItem("Trend: …", { reactive: false });
        this.menu.addMenuItem(this.trendItem);

        this.grindItem = new PopupMenu.PopupMenuItem("Grind: …", { reactive: false });
        if (this.show_grind)
            this.menu.addMenuItem(this.grindItem);

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        // Fan rows with inline meter
        this._fanItems = [];
        let fanCount = (st && st.fans && st.fans.length) ? st.fans.length : 2;
        for (let i = 0; i < fanCount; i++) {
            let item = new PopupMenu.PopupBaseMenuItem({ reactive: false });
            let meter = this._meterBox(5, 0);
            item.addActor(meter, { span: 0 });
            let label = new St.Label({ text: "…" });
            item.addActor(label, { expand: true });
            this.menu.addMenuItem(item);
            this._fanItems.push({ item: item, label: label, meter: meter });
        }

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        // GPU fan single toggle
        this.gpuSwitch = new PopupMenu.PopupSwitchMenuItem(
            "GPU fan", st ? !!st.gpu_fan_on : true);
        this.gpuSwitch.connect("toggled", Lang.bind(this, function (item, state) {
            if (this._updatingSwitch)
                return;
            if (state)
                this._spawn(HOME + "/.local/bin/fan-gpu-on");
            else
                this._spawn(HOME + "/.local/bin/fan-gpu-off");
            Main.notify(TITLE, state ? "GPU fan ON (max)" : "GPU fan OFF (hold)");
        }));
        this.menu.addMenuItem(this.gpuSwitch);

        let allMax = new PopupMenu.PopupMenuItem("All Max");
        allMax.connect("activate", Lang.bind(this, function () {
            this._spawn(HOME + "/.local/bin/fan-gpu-on");
            Main.notify(TITLE, "All fans max");
        }));
        this.menu.addMenuItem(allMax);

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        let tgOnce = new PopupMenu.PopupMenuItem("Thermal guard: apply now");
        tgOnce.connect("activate", Lang.bind(this, function () {
            this._spawn(this._repoRoot() + "/scripts/thermal-guard-once");
            Main.notify(TITLE, "Thermal guard applied");
        }));
        this.menu.addMenuItem(tgOnce);

        if (this.launch_cli !== false) {
            let openCli = new PopupMenu.PopupMenuItem("Open fanctl…");
            openCli.connect("activate", Lang.bind(this, function () {
                this._spawn("xfce4-terminal -e 'fanctl status; echo; read'");
            }));
            this.menu.addMenuItem(openCli);
        }

        if (this.launch_gui !== false) {
            let openGui = new PopupMenu.PopupMenuItem("Open Fan Control GUI…");
            openGui.connect("activate", Lang.bind(this, function () {
                // `fan-control` is the headless CLI alias; the GUI is
                // `fan-control-gui` on PATH. Prefer the installed absolute path,
                // then the legacy user-local path from older installs.
                let gui = "/usr/local/bin/fan-control-gui";
                let legacy = HOME + "/.local/bin/fan-control-gui";
                let probe = new Gio.File({ path: gui });
                this._spawn(probe.query_exists(null) ? gui : legacy);
            }));
            this.menu.addMenuItem(openGui);
        }

        this._applyStateToMenu(st);
    },

    _applyStateToMenu: function (st) {
        if (!st) {
            if (this.healthItem)
                this.healthItem.label.set_text("Health: unknown");
            if (this.guardItem)
                this.guardItem.label.set_text("Guard: —");
            return;
        }

        let health = st.health || "gray";
        if (this.healthItem) {
            this.healthItem.label.set_text("Health: " + health.toUpperCase());
            this._applyHealthClass(this.healthItem.label, health);
        }
        if (this.guardItem) {
            let lvl = (st.level !== undefined && st.level !== null) ? st.level : 0;
            let ok = st.apply_ok === false ? " (apply FAILED)" : "";
            this.guardItem.label.set_text(
                "Guard: level " + lvl + (lvl > 0 ? " THROTTLE" : "") + ok);
            this._applyHealthClass(
                this.guardItem.label,
                lvl >= 3 ? "red" : (lvl >= 1 ? "yellow" : "green"));
        }
        if (this.clockItem) {
            let a = st.actions || {};
            let mp = (a.max_perf !== undefined) ? a.max_perf : 100;
            let turbo = a.no_turbo ? "turbo off" : "turbo on";
            let gpuClk = (a.gpu_clock_pct !== undefined && a.gpu_clock_pct !== null)
                ? " · GPU " + a.gpu_clock_pct + "%" : "";
            this.clockItem.label.set_text("Clocks: CPU " + mp + "% · " + turbo + gpuClk);
            this._applyHealthClass(
                this.clockItem.label,
                mp < 60 ? "yellow" : "green");
        }
        if (this.trendItem) {
            let glyph = TREND_GLYPH[st.trend] || "?";
            this.trendItem.label.set_text("Trend: " + glyph + " " + (st.trend || "unknown"));
            this._applyHealthClass(
                this.trendItem.label,
                st.trend === "rising" ? "yellow" : (st.trend === "falling" ? "green" : ""));
        }
        if (this.grindItem) {
            let g = st.grind_score;
            this.grindItem.label.set_text(
                "Grind: " + (g === null || g === undefined ? "—" : g));
        }

        if (this._fanItems && st.fans) {
            for (let i = 0; i < this._fanItems.length && i < st.fans.length; i++) {
                let f = st.fans[i];
                let row = this._fanItems[i];
                let trend = TREND_GLYPH[st.trend] || "";
                let text = f.label + "  " + f.rpm + " rpm (" + f.pct_rpm + "%)";
                row.label.set_text(text);
                // Rebuild the meter only when the segment count actually changes.
                // This runs every 3s; recreating 10 St.Widgets with inline styles
                // on each tick forced ~200 needless CSS recomputes/min in the shell.
                if (row._segments !== f.segments) {
                    row._segments = f.segments;
                    row.meter.destroy_all_children();
                    for (let s = 0; s < 5; s++) {
                        let on = s < f.segments;
                        let seg = new St.Widget({
                            width: 8,
                            height: 3,
                            style: on
                                ? "background-color: #7ab8ff; border-radius: 1px;"
                                : "background-color: rgba(128,128,128,0.35); border-radius: 1px;"
                        });
                        row.meter.add_child(seg);
                    }
                }
            }
        }

        if (this.gpuSwitch) {
            this._updatingSwitch = true;
            try {
                this.gpuSwitch.setToggleState(!!st.gpu_fan_on);
                this.gpuSwitch.setStatus(st.gpu_fan_on ? "ON" : "OFF");
            } catch (e) { }
            this._updatingSwitch = false;
        }
    },

    _applyState: function (st) {
        this._state = st;

        if (this.show_icon === false) {
            this.set_applet_label("");
        } else if (st && st.label) {
            this.set_applet_label(st.label);
        } else {
            this.set_applet_label("…");
        }
        if (this.panel_icon)
            this.set_applet_icon_name(this.panel_icon);

        if (st) {
            let parts = [];
            if (st.health) parts.push(st.health);
            if (st.trend) parts.push(st.trend);
            if (st.level) parts.push("L" + st.level);
            this.set_applet_tooltip(
                TITLE + " — " + (parts.join(" · ") || "ok") +
                " · CPU " + (st.pkg_c !== null && st.pkg_c !== undefined ? st.pkg_c + "°C" : "?") +
                " · GPU " + (st.gpu_c !== null && st.gpu_c !== undefined ? st.gpu_c + "°C" : "?"));
            // Recompute menu labels without full rebuild (keep switch state)
            this._applyStateToMenu(st);
        } else {
            this.set_applet_tooltip(TITLE + " — no panel state (collector error)");
        }
    },

    _refresh: function () {
        this._readPanelStateAsync(Lang.bind(this, this._applyState));
    },

    _refreshTick: function () {
        this._refresh();
        return true;
    },

    on_applet_clicked: function (event) {
        this._refresh();
        this.menu.toggle();
    },

    on_applet_removed_from_panel: function () {
        if (this._refreshId) {
            Mainloop.source_remove(this._refreshId);
            this._refreshId = null;
        }
        if (this.settings)
            this.settings.finalize();
    }
};

function main(metadata, orientation, panelHeight, instance_id) {
    return new FanControlApplet(metadata, orientation, panelHeight, instance_id);
}
