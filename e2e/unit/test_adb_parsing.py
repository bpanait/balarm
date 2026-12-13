from harness.adb import (
    app_failures,
    find_node,
    parse_blocking_dialog,
    parse_keyguard_showing,
    parse_last_int,
    parse_ui_nodes,
    parse_wakefulness,
)

UI_DUMP = """UI hierchary dumped to: /sdcard/balarm_ui.xml
<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="com.android.systemui" content-desc="" clickable="false" bounds="[0,0][1080,2400]">
  <node index="0" text="Balarm" resource-id="android:id/title" class="android.widget.TextView" package="com.android.systemui" content-desc="" clickable="false" bounds="[100,300][400,360]" />
  <node index="1" text="DISMISS" resource-id="android:id/action0" class="android.widget.Button" package="com.android.systemui" content-desc="" clickable="true" bounds="[100,500][400,600]" />
  <node index="2" text="Dismiss" resource-id="" class="android.widget.TextView" package="com.android.systemui" content-desc="" clickable="false" bounds="[0,0][0,0]" />
</node>
</hierarchy>"""


def test_ui_dump_parsing_and_lookup():
    nodes = parse_ui_nodes(UI_DUMP)
    assert len(nodes) == 4
    node = find_node(nodes, "Dismiss")
    assert node is not None and node.clickable and node.center == (250, 550)
    assert find_node(nodes, "Enroll") is None


def test_dumpsys_parsers():
    assert parse_wakefulness("Power Manager State:\n  mWakefulness=Asleep\n  mWakefulnessChanging=false") == "Asleep"
    assert parse_keyguard_showing("  mDreamingLockscreen=true mDreamingSleepToken=null") is True
    assert parse_keyguard_showing("isKeyguardShowing=false") is False
    assert parse_keyguard_showing("nothing here") is None
    # The activity manager's KeyguardController wins over SystemUI's cached window-manager report.
    activities = "  mSleeping=false\n  KeyguardController:\n    mKeyguardShowing=false\n    isKeyguardShowing=true"
    assert parse_keyguard_showing(activities) is False
    assert parse_last_int("Stream 4 volume: 7\n") == 7
    assert parse_last_int("null") is None


def test_blocking_dialog_parser():
    assert parse_blocking_dialog("Window{99cfe13 u0 Application Not Responding: com.android.systemui}") == (
        "Not Responding",
        "com.android.systemui",
    )
    assert parse_blocking_dialog("Window{1 u0 Application Error: io.github.bpanait.balarm}") == ("Error", "io.github.bpanait.balarm")
    assert parse_blocking_dialog("Window{2 u0 io.github.bpanait.balarm/io.github.bpanait.balarm.ui.MainActivity}") is None


PKG = "io.github.bpanait.balarm"
LOGCAT = f"""12-13 19:30:42.802  2842  2842 E WindowManager: android.view.WindowLeaked: Activity {PKG}.ui.MainActivity has leaked window
12-13 19:31:00.100  3000  3000 E AndroidRuntime: FATAL EXCEPTION: main
12-13 19:31:00.100  3000  3000 E AndroidRuntime: Process: com.example.other, PID: 3000
12-13 19:31:01.100  3100  3100 E AndroidRuntime: FATAL EXCEPTION: main
12-13 19:31:01.100  3100  3100 E AndroidRuntime: Process: {PKG}, PID: 3100
12-13 19:31:05.000   632   700 E ActivityManager: ANR in {PKG} ({PKG}/.ui.MainActivity)
12-13 19:31:06.000   632   700 E ActivityManager: ANR in com.android.systemui
"""


def test_app_failures_only_reports_our_process():
    found = app_failures(LOGCAT, PKG)
    assert len(found) == 2
    assert "FATAL EXCEPTION" in found[0] and "3100" in found[0]
    assert f"ANR in {PKG}" in found[1]
    assert app_failures(LOGCAT, "com.example.absent") == []
