# Registry safety tests

Run these commands from the repository root. Use disposable environments outside the checkout.

## Recent Home Assistant

```sh
python3.14 -m venv /tmp/shelly-schedule-tests-current
/tmp/shelly-schedule-tests-current/bin/python -m pip install 'homeassistant==2026.12.3' requests
/tmp/shelly-schedule-tests-current/bin/python -m unittest discover -s tests -v
```

## Legacy device registry

```sh
python3.12 -m venv /tmp/shelly-schedule-tests-legacy
/tmp/shelly-schedule-tests-legacy/bin/python -m pip install 'homeassistant==2024.8.3' requests 'josepy<2'
/tmp/shelly-schedule-tests-legacy/bin/python -m unittest discover -s tests -v
```

The legacy environment needs `josepy<2` because its ACME dependency imports `ComparableX509`, which josepy 2 removed.
This constraint applies only to that historical test environment.

## Scope

The tests import the integration and real Home Assistant modules.
Registry contents, config entries, and discovery callbacks use isolated fixtures.
Device HTTP calls fail the tests if invoked.
No running Home Assistant instance or Shelly device is required.

Coverage includes:

- Empty orphan removal through Home Assistant's callback, without direct registry mutation.
- Existing sources, including disabled or offline entries, and unknown source identities.
- Both device ownership layouts, linked entities, child devices, and dependent devices.
- Cleanup limited to this integration's sensor entries, with helpers and renamed active sensors preserved.
- Cleanup blocked before successful discovery or after discovery failure.

These unit tests do not start the integration in Home Assistant or test physical schedules.
