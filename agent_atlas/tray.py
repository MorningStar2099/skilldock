"""Keep the WebView and its reading position alive when the user closes the form."""
import json
import http.client
from urllib.parse import urlsplit


def restore_running(data_dir):
    try:
        u = urlsplit(json.loads((data_dir / 'server.json').read_text('utf8'))['url'])
        if u.hostname != '127.0.0.1' or not u.port or not u.fragment:
            return False
        conn = http.client.HTTPConnection('127.0.0.1', u.port, timeout=2)
        try:
            conn.request('POST', '/api/window/show', b'{}', {'X-Atlas-Token': u.fragment})
            return conn.getresponse().status == 200
        finally:
            conn.close()
    except (ValueError, KeyError, OSError, http.client.HTTPException):
        return False


def install_tray(window, server, icon_path, data_dir):
    from System import Action
    from System.Drawing import Icon
    from System.Windows.Forms import (NotifyIcon, ContextMenuStrip, MouseButtons,
                                      FormWindowState, CloseReason, ToolStripMenuItem)
    window.events.shown.wait()
    form = window.native

    def setup():
        tray = NotifyIcon()
        tray.Text = 'SkillDock · 单击打开，右键退出'
        icon = Icon(str(icon_path))
        tray.Icon = icon
        menu = ContextMenuStrip()
        exiting = False

        def restore(*_):
            form.Show()
            if form.WindowState == FormWindowState.Minimized:
                form.WindowState = FormWindowState.Normal
            form.Activate()
            form.BringToFront()

        def quit_app(*_):
            nonlocal exiting
            exiting = True
            form.Close()

        def close(sender, event):
            if not exiting and event.CloseReason not in (CloseReason.WindowsShutDown, CloseReason.TaskManagerClosing, CloseReason.ApplicationExitCall) and tray.Visible:
                event.Cancel = True
                form.Hide()

        def clicked(sender, event):
            if event.Button == MouseButtons.Left:
                restore()

        def dispose(*_):
            tray.Visible = False
            tray.Dispose()
            icon.Dispose()
            menu.Dispose()

        for label, handler in [('打开 SkillDock', restore), ('退出 SkillDock', quit_app)]:
            item = ToolStripMenuItem(label)
            item.Click += handler
            menu.Items.Add(item)
        tray.ContextMenuStrip = menu
        tray.MouseClick += clicked
        form.FormClosing += close
        form.FormClosed += dispose
        tray.Visible = True
        server.tray = tray
        if getattr(server, "start_in_tray", False): form.Hide()
        server.show_window = lambda: form.BeginInvoke(Action(restore))
        server.quit_window = lambda: form.BeginInvoke(Action(quit_app))

    try:
        form.Invoke(Action(setup))
    except Exception:
        import traceback
        (data_dir / 'tray-error.log').write_text(traceback.format_exc(), encoding='utf8')

