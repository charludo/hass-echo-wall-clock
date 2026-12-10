<!-- ha-marketplace:exclude-start -->

<div align="center">
  <img src="https://raw.githubusercontent.com/charludo/hass-echo-wall-clock/refs/heads/main/custom_components/echo_wall_clock/brand/logo@2x.png" alt="hass-echo-wall-clock" height="512px"/>
  <h1>hass-echo-wall-clock</h1>
</div>

<p align="center">
	Use an Echo Wall Clock with Home Assistant instead of Amazon's Alexa/Echo devices.
</p>

<p align="center">
	<a href="https://github.com/charludo/hass-echo-wall-clock/stargazers">
		<img alt="Stars" src="https://img.shields.io/github/stars/charludo/hass-echo-wall-clock?style=for-the-badge&logo=starship&color=F3B562&logoColor=D9E0EE&labelColor=302D41"></a>
	<a href="https://github.com/charludo/hass-echo-wall-clock/issues">
		<img alt="Issues" src="https://img.shields.io/github/issues/charludo/hass-echo-wall-clock?style=for-the-badge&logo=bilibili&color=F06060&logoColor=D9E0EE&labelColor=302D41"></a>
	<a href="https://github.com/charludo/hass-echo-wall-clock">
		<img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/charludo/hass-echo-wall-clock/nix.yml?color=8CBEB2&label=TESTS&logo=githubactions&style=for-the-badge&logoColor=D9E0EE&labelColor=302D41"/></a>
</p>

&#160;

<!-- ha-marketplace:exclude-end -->

I appear to be one of the only people on the planet who actually *likes* the Echo Wall Clock, judging by how quickly it got discontinued in 2019.
I've owned it since it was originally launched, and used it uncountable times each day since, both as a "normal" clock to tell the time, and to quickly glance at the state of my timer(s).
For obvious reasons (privacy concerns with the Alexa ecosystem, Home Assistant just simply being better in every meaningful way,...), I got rid of my Alexa Echo ~~wiretaps~~ voice assistants earlier this year, and migrated fully to Home Assistant's voice assistants.

Fully, except for the Echo Wall Clock, which lay dead and unused. Until now!

I'm happy to say that this integration provides full support for the device in Home Assistant.

That includes:

- The clock shows the correct time and is updated by Home Assistant regularly.
- The notification LED can be turned on/off at will.
- The LED ring shows timers (yes, plural!), which are indicated exactly like they are with an Echo connected to it.
- The usual flashing animation for ringing timers/reminders plays.
- Battery life is, as far as I've observed, the same as before.

The only limitation is that you need to connect it via Bluetooth "Classic", as the Wall Clock does not support Bluetooth LE.
Home Assistant's default Bluetooth integration on the other hand *only* supports Bluetooth LE.
This integration therefore also handles that side of things.
It's fully compatible with the default integration, just make sure that your Bluetooth chip also supports non-LE (which, in all likelihood, it does).

&#160;

### 📽 Demo

Here's a short demo video.

[Demo Video](https://github.com/user-attachments/assets/7a2c04bc-c30a-4d38-ab48-d174790eb46c)

&#160;

### 💡 How it works

While the clock misses its Echo, it opens a Bluetooth link about once a minute and looks for a Serial Port service on the other end.
Home Assistant publishes one through BlueZ, and when the link comes up it connects back to the clock's data channel, sends the time and every alert it should show, and stays connected, sending the time again every half hour.
If the clock goes away (new batteries, out of range), it is brought up to date when it is back.

The messages are derived from the Alexa Gadgets Toolkit's, and should be byte for byte what a "real" Echo sends.
Amazon did not build in **any** mechanism to authenticate an Echo towards the clock.

Do with that as you will. Lucky us, in any case.

&#160;

### 📋 Requirements

- **Classic Bluetooth through BlueZ**: The clock isn't Bluetooth LE, so Home Assistant's own Bluetooth stack can't reach it. The integration talks to BlueZ over the system D-Bus and needs a Python built with Bluetooth sockets.
- **A powered Bluetooth adapter within range of the clock**: A few metres through walls should work. It can be the same one Home Assistant's own Bluetooth integration uses.
- **`CAP_NET_RAW` for Home Assistant**: To put the idle link into power saving mode. Without it everything works, but the clock's batteries last about a week instead of months (a [repair](#-repairs) will inform you if this is the case).
- **The clock disconnected from its Echo**: Remove it in the Alexa app or just chuck the ~~stupid spyware~~ Echo into the garbage.

#### By installation type

| Installation | What to do |
| --- | --- |
| **Home Assistant OS** | Works as is. |
| **Container** (Docker, Podman) | Run with `--network=host` (the kernel only allows Bluetooth sockets in the host's network namespace) and mount the host's D-Bus with `-v /run/dbus:/run/dbus:ro`, as for Home Assistant's own Bluetooth. BlueZ must run on the host. `NET_RAW` is among Docker's default capabilities. If you drop capabilities, make sure you keep this one. |
| **Core** (Python venv) | The host's BlueZ and D-Bus are used directly. Give the Home Assistant process `CAP_NET_RAW` (for example `AmbientCapabilities=CAP_NET_RAW` in its systemd unit). Under systemd sandboxing, `RestrictAddressFamilies` must include `AF_BLUETOOTH`. |
| **NixOS** (`services.home-assistant`) | Add `systemd.services.home-assistant.serviceConfig.RestrictAddressFamilies = [ "AF_BLUETOOTH" ];` and, for power saving, `AmbientCapabilities = [ "CAP_NET_RAW" ]`. |
| **ESPHome, Shelly Bluetooth proxies** | Not supported. They relay Bluetooth LE only. |
| **macOS, Windows** | Not supported. BlueZ is Linux-only. |

&#160;

<!-- ha-marketplace:exclude-start -->

### 📦 Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=charludo&repository=hass-echo-wall-clock&category=integration)

Requires Home Assistant 2026.11 or newer.

1. In Home Assistant, open **Settings** -> **Marketplace** and choose **Add from link**.
1. Enter `charludo/hass-echo-wall-clock` (connect to GitHub if asked) and install it.
1. Restart Home Assistant.
1. Add the integration: [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=echo_wall_clock)

&#160;

<!-- ha-marketplace:exclude-end -->

### ⚙️ Configuration

**Settings** -> **Devices & services** -> **Add integration** -> **Echo Wall Clock**.
Choose your Bluetooth adapter (if you have multiple).
A clock the adapter has already paired with (e.g. re-pairing) is offered directly, otherwise put the clock into pairing mode, and Home Assistant looks for it for 20 seconds, pairs and adds it.

Options provided:

| Option | Default | Meaning |
| --- | --- | --- |
| **Ring for** | 600 s (10 to 3600) | How long a due alert is left ringing before it's cancelled automatically. |
| **Show timer helpers** | on | Running `timer.*` helpers appear on the clock. |
| **Show voice timers** | on | Timers set by voice through Assist appear on the clock. |

&#160;

### ⏱️ Timers from elsewhere

- **Timer helpers** (`timer.*`): If the config option is enabled, these helpers are mirrored on the Wall Clock.
- **Voice timers** ("set a timer for 5 minutes" through Assist): the same, including adding or removing time.
  Timers with a conversation command are left out.
  Home Assistant only tells the satellite about these, so the integration listens in on Home Assistant's internal timer handling.
- **Which ones**: if the clock's device has an area, only timers from that area (the helper's own area, or the satellite's) and timers without any area.
  Without an area, all timers.
- **When one finishes**, it is gone from Home Assistant at once, but the clock rings for **Ring for** like any due alert. `cancel_alert` stops it earlier.
- They are alerts like any other, with the IDs `timer:<entity id>` and `voice:<timer id>`.

&#160;

### 🔍 Actions

All take an optional `device_id`, needed only when you have more than one Wall Clock.
Except `list_alerts` and `sync_time`, they return the alert they changed (`alert_id`, `token`, `kind`, `at`, `label`, `ringing`).

| Action | Fields | |
| --- | --- | --- |
| `set_timer` | `duration`, `alert_id`?, `label`? | A timer on the LED ring. |
| `set_alarm` | `at`, `alert_id`?, `label`? | `at`: a date and time (in Home Assistant's time zone), or a time of day (the next one). |
| `set_reminder` | `at`, `alert_id`?, `label`? | Same as an alarm, shown as a reminder. |
| `update_alert` | `alert_id`, one of `at`, `duration`, `extend` | Moves it. `extend` may be negative and counts from now if the alert is already due. Moving it into the past cancels it (`cancelled: true`). |
| `cancel_alert` | `alert_id` | Also stops a ringing alert. |
| `cancel_all` | `kind`? | Returns the cancelled `alert_id`s as `cancelled`. |
| `list_alerts` | `kind`? | Only returns `connected` and the alerts, soonest first. |
| `sync_time` | | Sends the time now. |

`kind` is `timer`, `alarm` or `reminder`.
`alert_id` is yours to choose (any text), so a caller can use its own IDs.

&#160;

### 🧭 Entities and events

Per clock:

- `binary_sensor.*_connected`: whether the clock is connected now. Its `adapter_powered` attribute shows whether the adapter is on.
- `sensor.*_next_timer`, `*_next_alarm`, `*_next_reminder`: when the next one is due (or was, while it rings), with all of that kind in the `alerts` attribute.
- `button.*_sync_time`: sends the time now.

Events carry the alert's fields plus `device_id` and `address`:

- `echo_wall_clock_alert_due`: an alert is due.
- `echo_wall_clock_alert_ended`: a due alert ended. `reason` is `cancelled`, `timeout` (it rang for **Ring for**) or `expired` (it ran out while Home Assistant was down).
  Alerts cancelled before they were due don't fire.

&#160;

### 🛠️ Repairs

| Repair | When | What to do |
| --- | --- | --- |
| **The clock can't save power** (`no_power_saving`) | Home Assistant lacks `CAP_NET_RAW`. | Give it the capability (see [Requirements](#-requirements)) and restart. The clock works meanwhile. |
| **BlueZ refuses access** (`bluez_access_denied`) | BlueZ answers but refuses the Serial Port record the clock looks for. | Container: mount the host's D-Bus and allow the user to talk to `org.bluez` in the host's D-Bus policy. Core: the same policy entry. HAOS: check the Bluetooth host service. |
| **Can't use Bluetooth sockets** (`bluetooth_sockets_blocked_<entry>`) | The clock is connected, but the system refuses Bluetooth sockets. | Container: `--network=host`. Core: allow `AF_BLUETOOTH` in `RestrictAddressFamilies`. HAOS: check the Bluetooth host service. |
| **The adapter is gone** (`adapter_missing_<entry>`) | The adapter the clock was paired with isn't there, for example after replacing it. | Remove the clock from Home Assistant and add it again with a new adapter. |
| **Not paired any more** (`clock_not_paired_<entry>`) | Bluetooth no longer knows the clock as paired, for example after a restore or wiped Bluetooth data. | Remove the clock and add it again, with the clock in pairing mode. |

&#160;

Echo and Alexa are trademarks of Amazon. This project isn't affiliated with or endorsed by Amazon.

&#160;
