from harness.adb import find_node, parse_keyguard_showing, parse_last_int, parse_ui_nodes, parse_wakefulness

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
    assert parse_last_int("Stream 4 volume: 7\n") == 7
    assert parse_last_int("null") is None
