---
name: flutter-mobile
description: How to build and test a Flutter mobile app for Android and iOS.
---

# flutter-mobile

Applies when the project contains a Flutter app (a pubspec.yaml that depends on `flutter`). Otherwise ignore this skill.

- Sound null safety; follow the state management and folder layout the app already uses, and do not add a second one.
- Small widgets; business logic outside widgets so it can be unit-tested.
- Secrets and tokens go in platform secure storage (Keychain on iOS, Keystore on Android, for example through `flutter_secure_storage`), never in shared preferences, plain files or logs.
- Camera, microphone, location and storage access: declare the permission and its user-facing reason in `AndroidManifest.xml` and `Info.plist`, ask at the moment of use, and handle refusal.
- Use native platform code (platform channels) only when no maintained package covers the need; keep it small and documented.
- No hard-coded server URLs or keys: pass configuration with `--dart-define` or the project's flavours.
- Before finishing run `dart format`, `flutter analyze` and `flutter test`. Integration tests need a device or emulator: if none is available, say so instead of claiming they passed.
