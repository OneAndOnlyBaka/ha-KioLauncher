# Changelog

What is new for the people who use it. The text of a release is made from the section of its version.

## 1.0.0

Sets up tablets with [KioLauncher](https://github.com/OneAndOnlyBaka/KioLauncher) from Home Assistant and manages
them together.

### New

- An assistant connects a tablet by a code: broker, address and a user of its own, all encrypted and signed. It
  switches the setup page on the tablet off again when it is done, or when you give up.
- If the broker does not encrypt yet, the assistant makes the certificate and shows every line Mosquitto needs.

### Works with

KioLauncher 0.4.0 or later, Home Assistant 2026.11 or later.
