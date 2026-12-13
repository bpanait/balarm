`emulator_controller.proto` is copied unmodified from Android Emulator 37.3.10
(`$ANDROID_HOME/emulator/lib/`), Apache License 2.0, The Android Open Source Project.

The harness generates bindings from the installed emulator's copy when `ANDROID_HOME`
is set, so they match the emulator under test. This copy is only the fallback for
offline unit tests on machines without the emulator.
