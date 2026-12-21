# Wi-Fi Diagnostics

A small, standalone, read-only Windows Wi-Fi diagnostic utility. It reports the
active connection's SSID, signal, security mode, radio/channel, link rates, and
nearby radio counts by channel. It gives local recommendations for weak signal,
legacy/open security, and busy channels.

The local link/security indicator combines signal strength and authentication
type. It is not a measurement of internet speed or end-to-end connectivity.

## Run

Requires Windows 10/11 and Python 3.10 or newer. No third-party packages are
required.

```powershell
python .\wifi_diagnostics\wifi_diagnostics.py
```

Use `--json` for machine-readable output, or `--no-scan` to report only the
current interface:

```powershell
python .\wifi_diagnostics\wifi_diagnostics.py --json
python .\wifi_diagnostics\wifi_diagnostics.py --no-scan
```

The tool only runs `netsh wlan show interfaces` and, unless `--no-scan` is used,
`netsh wlan show networks mode=bssid`. It does not retrieve or display saved
passwords, capture traffic, change adapter settings, attempt connections, or
send data to a remote service. Nearby network names are shown only in the local
process output and are not saved. Windows may require Location services
permission for WLAN status; the utility reports access errors but does not
change privacy settings or elevate itself.

## Tests

Run the offline tests without accessing a wireless adapter:

```powershell
python -m unittest discover -s .\wifi_diagnostics\tests -v
```
