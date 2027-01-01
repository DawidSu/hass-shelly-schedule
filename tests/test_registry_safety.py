"""Registry cleanup tests with real HA imports and isolated registry fixtures."""
from __future__ import annotations

from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components import shelly_schedule as integration


class Entities(dict):
    def get_entries_for_device_id(self, device_id, include_disabled_entities):
        return [
            entry for entry in self.values()
            if entry.device_id == device_id
            and (include_disabled_entities or entry.disabled_by is None)
        ]


def entity(eid, uid=None, *, owner="schedule", platform="shelly_schedule",
           device_id=None, disabled_by=None):
    return NS(
        entity_id=eid, unique_id=uid or "shelly_schedule_" + eid,
        config_entry_id=owner, platform=platform,
        device_id=device_id, disabled_by=disabled_by,
    )


def device(did="orphan", *, owner="schedule", mac="020000000001", via=None):
    return NS(
        id=did, config_entry_id=owner, via_device_id=via,
        identifiers={("shelly", mac)} if mac else set(),
    )


class RegistrySafetyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sources = [NS(entry_id="source", unique_id="020000000002")]
        self.hass = NS(config_entries=NS(async_entries=Mock(return_value=self.sources)))
        self.entry = NS(entry_id="schedule", options={})
        self.coord = integration.ShellyScheduleCoordinator(self.hass, self.entry)
        self.coord._devices_loaded = True
        self.entities = Entities()
        self.removed = []
        self.entity_registry = NS(entities=self.entities, async_remove=self.remove_entity)
        self.device_registry = NS(devices={})
        self.children = []
        self.start_patch(er, "async_get", return_value=self.entity_registry)
        self.start_patch(dr, "async_get", return_value=self.device_registry)
        self.start_patch(ar, "async_get", return_value=NS())
        self.start_patch(dr, "async_entries_for_parent_device", return_value=self.children, create=True)
        self.http_get = self.start_patch(integration.requests, "get", side_effect=AssertionError("Unexpected device I/O"))
        self.http_post = self.start_patch(integration.requests, "post", side_effect=AssertionError("Unexpected device I/O"))
        self.start_patch(integration._LOGGER, "warning")
        self.start_patch(integration._LOGGER, "exception")

    async def asyncTearDown(self):
        self.http_get.assert_not_called()
        self.http_post.assert_not_called()

    def start_patch(self, target, name, **kwargs):
        patcher = patch.object(target, name, **kwargs)
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def remove_entity(self, eid):
        self.removed.append(eid)
        del self.entities[eid]

    async def removable(self, target=None):
        handler = getattr(integration, "async_remove_config_entry_device", None)
        self.assertIsNotNone(handler, "Provide HA's supported device removal callback")
        return await handler(self.hass, self.entry, target or device())

    def add_entity(self, entry):
        self.entities[entry.entity_id] = entry

    async def cleanup(self):
        await integration._svc_cleanup_orphaned_sensors(self.coord, NS(data={}))

    async def test_empty_orphan_can_be_removed_without_registry_mutation(self):
        self.assertTrue(await self.removable())
        self.assertEqual(self.removed, [])
        self.hass.config_entries.async_entries.assert_called_once_with("shelly")

    async def test_no_shelly_sources_allows_empty_orphan_removal(self):
        self.sources.clear()
        self.assertTrue(await self.removable())

    async def test_legacy_config_entries_membership_allows_removal(self):
        target = device()
        del target.config_entry_id
        target.config_entries = {"schedule"}
        self.assertTrue(await self.removable(target))

    async def test_legacy_foreign_config_entry_is_preserved(self):
        target = device()
        del target.config_entry_id
        target.config_entries = {"other"}
        self.assertFalse(await self.removable(target))

    async def test_current_owner_takes_precedence_over_legacy_membership(self):
        target = device(owner="other")
        target.config_entries = {"schedule"}
        self.assertFalse(await self.removable(target))

    async def test_missing_owner_is_preserved(self):
        target = device()
        del target.config_entry_id
        self.assertFalse(await self.removable(target))

    async def test_older_ha_without_child_device_api_allows_empty_orphan(self):
        with patch.object(dr, "async_entries_for_parent_device", None):
            self.assertTrue(await self.removable())

    async def test_source_presence_blocks_removal_even_if_offline(self):
        self.sources.append(NS(entry_id="offline", unique_id="020000000001", state="setup_retry"))
        self.assertFalse(await self.removable())

    async def test_disabled_source_blocks_removal(self):
        self.sources.append(NS(entry_id="disabled", unique_id="020000000001", disabled_by="user"))
        self.assertFalse(await self.removable())

    async def test_source_mac_normalization_blocks_removal(self):
        self.sources.append(NS(entry_id="source2", unique_id="02:aa:bb:cc:dd:ee"))
        self.assertFalse(await self.removable(device(mac="02-AA-BB-CC-DD-EE")))

    async def test_unknown_source_identity_blocks_removal(self):
        self.sources.append(NS(entry_id="unknown", unique_id=None))
        self.assertFalse(await self.removable())

    async def test_other_config_entry_is_preserved(self):
        self.assertFalse(await self.removable(device(owner="other")))

    async def test_device_without_shelly_identity_is_preserved(self):
        self.assertFalse(await self.removable(device(mac=None)))

    async def test_non_shelly_identity_is_preserved(self):
        target = device()
        target.identifiers = {("shelly_schedule", "source")}
        self.assertFalse(await self.removable(target))

    async def test_device_with_enabled_entity_is_preserved(self):
        self.add_entity(entity("sensor.keep", device_id="orphan"))
        self.assertFalse(await self.removable())

    async def test_device_with_disabled_entity_is_preserved(self):
        self.add_entity(entity("sensor.disabled", device_id="orphan", disabled_by="user"))
        self.assertFalse(await self.removable())

    async def test_child_device_is_preserved(self):
        target = device()
        target.parent_device_id = "parent"
        self.assertFalse(await self.removable(target))

    async def test_device_with_child_device_is_preserved(self):
        self.children.append(NS(id="child"))
        self.assertFalse(await self.removable())

    async def test_device_used_as_bridge_is_preserved(self):
        self.device_registry.devices["dependent"] = device("dependent", via="orphan")
        self.assertFalse(await self.removable())

    async def test_cleanup_removes_only_owned_orphan_sensor(self):
        self.add_entity(entity("sensor.orphan"))
        await self.cleanup()
        self.assertEqual(self.removed, ["sensor.orphan"])

    async def test_cleanup_preserves_all_eight_helpers(self):
        ids = ["select.device", "select.gen1_device", "select.days", "select.action",
               "number.schedule_id", "number.position", "time.schedule", "switch.gen1_enabled"]
        for eid in ids:
            self.add_entity(entity(eid))
        await self.cleanup()
        self.assertEqual(self.removed, [])
        self.assertEqual(set(self.entities), set(ids))

    async def test_cleanup_preserves_other_config_entries(self):
        self.add_entity(entity("sensor.other_entry", owner="other"))
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_cleanup_preserves_other_integrations(self):
        self.add_entity(entity("sensor.other_integration", platform="other"))
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_cleanup_preserves_foreign_unique_id(self):
        self.add_entity(entity("sensor.foreign", "other_unique_id"))
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_cleanup_preserves_active_sensor(self):
        self.add_entity(entity("sensor.active", "shelly_schedule_active"))
        self.coord._sensors["sensor.active"] = NS(unique_id="shelly_schedule_active")
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_cleanup_preserves_renamed_active_sensor(self):
        self.add_entity(entity("sensor.renamed", "shelly_schedule_active"))
        self.coord._sensors["sensor.original"] = NS(unique_id="shelly_schedule_active")
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_cleanup_preserves_disabled_active_sensor(self):
        self.add_entity(entity("sensor.disabled", "shelly_schedule_active", disabled_by="user"))
        self.coord._sensors["sensor.disabled"] = NS(unique_id="shelly_schedule_active")
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_cleanup_preserves_offline_active_sensor(self):
        self.add_entity(entity("sensor.offline", "shelly_schedule_offline"))
        self.coord._sensors["sensor.offline"] = NS(unique_id="shelly_schedule_offline", available=False)
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_cleanup_does_nothing_before_discovery(self):
        self.coord._devices_loaded = False
        self.add_entity(entity("sensor.not_discovered_yet"))
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_new_coordinator_is_not_ready_for_cleanup(self):
        coord = integration.ShellyScheduleCoordinator(self.hass, self.entry)
        self.assertIs(getattr(coord, "_devices_loaded", None), False)

    async def test_completed_empty_discovery_allows_cleanup(self):
        self.hass.config_entries.async_entries.return_value = []
        self.coord._devices_loaded = False
        await self.coord.load_devices()
        self.assertIs(self.coord._devices_loaded, True)

    async def test_successful_discovery_marks_sensor_active(self):
        self.hass.config_entries.async_entries.return_value = [NS(
            entry_id="source", title="Example", unique_id="020000000002",
            data={"host": "example.invalid", "gen": 2},
        )]
        await self.coord.load_devices()
        self.assertTrue(self.coord._devices_loaded)
        self.assertIn("sensor.shelly_example_schedule", self.coord._sensors)
        self.add_entity(entity("sensor.renamed_example", "shelly_schedule_shelly_example"))
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_failed_discovery_blocks_cleanup(self):
        self.hass.config_entries.async_entries.side_effect = RuntimeError("fixture failure")
        self.add_entity(entity("sensor.keep_after_error"))
        await self.coord.load_devices()
        self.assertIs(self.coord._devices_loaded, False)
        await self.cleanup()
        self.assertEqual(self.removed, [])

    async def test_entity_setup_failure_blocks_cleanup(self):
        self.hass.config_entries.async_entries.return_value = [NS(
            entry_id="source", title="Example", unique_id="020000000002",
            data={"host": "example.invalid", "gen": 2},
        )]
        self.coord.async_add_sensor_entities = Mock(side_effect=RuntimeError("fixture failure"))
        await self.coord.load_devices()
        self.assertIs(self.coord._devices_loaded, False)
        self.add_entity(entity("sensor.keep_after_partial_discovery"))
        await self.cleanup()
        self.assertEqual(self.removed, [])


if __name__ == "__main__":
    unittest.main()
