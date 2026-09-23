const Applet = imports.ui.applet;
const GLib = imports.gi.GLib;
const Lang = imports.lang;
const Mainloop = imports.mainloop;
const PopupMenu = imports.ui.popupMenu;
const Main = imports.ui.main;

const UUID = "fan-control@local";
const TITLE = "Fan Control";
const HOME = GLib.get_home_dir();
const FC_ROOT = HOME + "/fan_control";
const REFRESH_SECS = 3;

function FanControlApplet(metadata, orientation, panelHeight, instance_id) {
    this._init(metadata, orientation, panelHeight, instance_id);
}

FanControlApplet.prototype = {
    __proto__: Applet.TextIconApplet.prototype,

    _init: function (metadata, orientation, panelHeight, instance_id) {
        Applet.TextIconApplet.prototype._init.call(this, orientation, panelHeight, instance_id);
        try {
            this._refreshId = null;
            this._busy = false;
            this.menuManager = new PopupMenu.PopupMenuManager(this);
            this.menu = new Applet.AppletPopupMenu(this, orientation);
            this.menuManager.addMenu(this.menu);
            this.set_applet_icon_name("sensors-fan-symbolic");
            this.set_applet_tooltip(TITLE + " — click for controls");
            this._buildMenu();
            this._refresh();
            this._refreshId = Mainloop.timeout_add_seconds(
                REFRESH_SECS, Lang.bind(this, this._refreshTick));
        } catch (e) {
            global.logError(UUID + ": init failed: " + e.message);
        }
    },

    _spawn: function (cmdline) {
        try {
            GLib.spawn_command_line_async(cmdline);
        } catch (e) {
            global.logError(UUID + ": spawn: " + e.message);
        }
    },

    _readJson: function (path) {
        try {
            let ok = GLib.file_get_contents(path);
            if (!ok[0]) return null;
            return JSON.parse(String(ok[1]));
        } catch (e) {
            return null;
        }
    },

    _buildMenu: function () {
        this.menu.removeAll();

        let header = new PopupMenu.PopupMenuItem(TITLE, { reactive: false });
        this.menu.addMenuItem(header);
        this.statusItem = new PopupMenu.PopupMenuItem("Status: …", { reactive: false });
        this.menu.addMenuItem(this.statusItem);
        this.tempItem = new PopupMenu.PopupMenuItem("Temp: …", { reactive: false });
        this.menu.addMenuItem(this.tempItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        let gpuOff = new PopupMenu.PopupMenuItem("GPU Fan OFF (hold)");
        gpuOff.connect("activate", Lang.bind(this, function () {
            this._spawn(HOME + "/.local/bin/fan-gpu-off");
            Main.notify(TITLE, "GPU fan hold OFF (CPU max)");
        }));
        this.menu.addMenuItem(gpuOff);

        let gpuOn = new PopupMenu.PopupMenuItem("GPU Fan ON (max)");
        gpuOn.connect("activate", Lang.bind(this, function () {
            this._spawn(HOME + "/.local/bin/fan-gpu-on");
            Main.notify(TITLE, "GPU fan max");
        }));
        this.menu.addMenuItem(gpuOn);

        let allMax = new PopupMenu.PopupMenuItem("All Max");
        allMax.connect("activate", Lang.bind(this, function () {
            this._spawn(HOME + "/.local/bin/fan-gpu-on");
        }));
        this.menu.addMenuItem(allMax);

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        let tgOnce = new PopupMenu.PopupMenuItem("Thermal guard: apply now");
        tgOnce.connect("activate", Lang.bind(this, function () {
            this._spawn("pkexec env PYTHONPATH=" + GLib.shell_quote(FC_ROOT) +
                " /usr/bin/python3 -m fan_control.thermal_guard --once");
        }));
        this.menu.addMenuItem(tgOnce);

        let openCli = new PopupMenu.PopupMenuItem("Open fanctl…");
        openCli.connect("activate", Lang.bind(this, function () {
            this._spawn("xfce4-terminal -e 'fanctl status; echo; read'");
        }));
        this.menu.addMenuItem(openCli);

        let openGui = new PopupMenu.PopupMenuItem("Open Fan Control GUI…");
        openGui.connect("activate", Lang.bind(this, function () {
            this._spawn(HOME + "/.local/bin/fan-control");
        }));
        this.menu.addMenuItem(openGui);
    },

    _refresh: function () {
        let tg = this._readJson("/tmp/thermal_guard_state.json");
        let grind = this._readJson("/tmp/grind_detect_state.json");
        let pkg = tg ? tg.pkg_c : null;
        let gpu = tg ? tg.gpu_c : null;
        let level = tg ? tg.level : null;
        let score = grind ? grind.score : null;

        let parts = [];
        if (pkg !== null) parts.push("CPU " + pkg + "°C");
        if (gpu !== null) parts.push("GPU " + gpu + "°C");
        if (level !== null) parts.push("L" + level);
        if (score !== null) parts.push("g" + score);
        let label = parts.length ? parts.join(" ") : "…";
        if (label.length > 24) label = label.slice(0, 23) + "…";
        this.set_applet_label(label);
        this.set_applet_tooltip(TITLE + " — " + (parts.join(" · ") || "waiting for sensors"));
        this.statusItem.label.set_text("Guard: " + (level !== null ? "level " + level : "off"));
        this.tempItem.label.set_text(
            "Temp: " + (pkg !== null ? pkg : "?") + "°C / GPU " + (gpu !== null ? gpu : "?") + "°C");

        // Color icon by heat
        if (pkg !== null && pkg >= 97) {
            this.set_applet_icon_name("sensors-fan-symbolic");
        } else {
            this.set_applet_icon_name("sensors-fan-symbolic");
        }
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
    }
};

function main(metadata, orientation, panelHeight, instance_id) {
    return new FanControlApplet(metadata, orientation, panelHeight, instance_id);
}
