"""Config flow for the Cisco Meraki integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from meraki import APIError

from .api import async_close_client, async_create_client, is_auth_error
from .const import (
    CONF_CLIENT_NETWORKS,
    CONF_CLIENT_SSIDS,
    CONF_CLIENT_VLANS,
    CONF_NETWORKS,
    CONF_ORGANIZATION_ID,
    CONF_TRACK_CLIENTS,
    DOMAIN,
    LOGGER,
)
from .device_tracker import tracks_clients

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .coordinator import MerakiConfigEntry

API_KEY_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
    }
)


def _networks_selector(networks: list[dict[str, Any]]) -> SelectSelector:
    options = [
        SelectOptionDict(
            value=network["id"], label=network.get("name") or network["id"]
        )
        for network in sorted(networks, key=lambda n: (n.get("name") or "").lower())
    ]
    return SelectSelector(
        SelectSelectorConfig(
            options=options, multiple=True, mode=SelectSelectorMode.DROPDOWN
        )
    )


def networks_schema(networks: list[dict[str, Any]]) -> vol.Schema:
    """Return a schema to pick networks; an empty selection means all of them."""
    return vol.Schema({vol.Optional(CONF_NETWORKS): _networks_selector(networks)})


def options_schema(
    networks: list[dict[str, Any]], ssids: list[str], *, track_clients: bool
) -> vol.Schema:
    """Return the options: networks, and which clients get a tracker."""
    return vol.Schema(
        {
            vol.Optional(CONF_NETWORKS): _networks_selector(networks),
            vol.Required(CONF_TRACK_CLIENTS, default=track_clients): BooleanSelector(),
            vol.Optional(CONF_CLIENT_NETWORKS): _networks_selector(networks),
            # VLAN IDs are typed in; the API has no list of a network's VLANs that
            # works for every network type.
            vol.Optional(CONF_CLIENT_VLANS): SelectSelector(
                SelectSelectorConfig(
                    options=[],
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            # Only access points' SSIDs are listed; those of security appliances and
            # teleworker gateways can be typed in.
            vol.Optional(CONF_CLIENT_SSIDS): SelectSelector(
                SelectSelectorConfig(
                    options=ssids,
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        }
    )


MAX_VLAN_ID = 4094


def _is_vlan_id(value: Any) -> bool:
    try:
        return 1 <= int(str(value).strip()) <= MAX_VLAN_ID
    except ValueError:
        return False


class MerakiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Cisco Meraki."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._api_key: str = ""
        self._organizations: dict[str, str] = {}
        self._organization_id: str = ""
        self._networks: list[dict[str, Any]] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the API key and look up the organizations it can access."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._api_key = user_input[CONF_API_KEY]
            organizations, error = await self._async_fetch_organizations(self._api_key)
            if error:
                errors["base"] = error
            elif not organizations:
                errors["base"] = "no_organizations"
            else:
                self._organizations = organizations
                if len(organizations) == 1:
                    return await self._async_select_organization(
                        next(iter(organizations))
                    )
                return await self.async_step_organization()

        return self.async_show_form(
            step_id="user", data_schema=API_KEY_SCHEMA, errors=errors
        )

    async def async_step_organization(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick one of the accessible organizations."""
        if user_input is not None:
            return await self._async_select_organization(
                user_input[CONF_ORGANIZATION_ID]
            )

        options = [
            SelectOptionDict(value=org_id, label=name)
            for org_id, name in sorted(
                self._organizations.items(), key=lambda item: item[1].lower()
            )
        ]
        return self.async_show_form(
            step_id="organization",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ORGANIZATION_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
        )

    async def async_step_networks(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick which networks of the organization to include."""
        if user_input is not None:
            return self._async_create_org_entry(user_input.get(CONF_NETWORKS, []))

        return self.async_show_form(
            step_id="networks",
            data_schema=networks_schema(self._networks),
            description_placeholders={
                "organization": self._organizations[self._organization_id]
            },
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002
    ) -> ConfigFlowResult:
        """Start reauthentication after the API key stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new API key."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            organizations, error = await self._async_fetch_organizations(
                user_input[CONF_API_KEY]
            )
            if error:
                errors["base"] = error
            elif entry.unique_id not in organizations:
                errors["base"] = "organization_not_accessible"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: user_input[CONF_API_KEY]}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=API_KEY_SCHEMA,
            description_placeholders={"organization": entry.title},
            errors=errors,
        )

    async def _async_select_organization(
        self, organization_id: str
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(organization_id)
        self._abort_if_unique_id_configured()
        self._organization_id = organization_id

        client = await async_create_client(self.hass, self._api_key)
        try:
            self._networks = await client.organizations.getOrganizationNetworks(
                organization_id, total_pages="all"
            )
        except APIError as err:
            LOGGER.debug("Could not list networks: %s", err)
            return self.async_abort(reason="cannot_connect")
        finally:
            await async_close_client(client)

        if len(self._networks) <= 1:
            return self._async_create_org_entry([])
        return await self.async_step_networks()

    @callback
    def _async_create_org_entry(self, networks: list[str]) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._organizations[self._organization_id],
            data={
                CONF_API_KEY: self._api_key,
                CONF_ORGANIZATION_ID: self._organization_id,
            },
            # Client trackers are turned on in the options.
            options={CONF_NETWORKS: networks, CONF_TRACK_CLIENTS: False},
        )

    async def _async_fetch_organizations(
        self, api_key: str
    ) -> tuple[dict[str, str], str | None]:
        """Return ({org_id: name}, error_key) for the given API key."""
        client = await async_create_client(self.hass, api_key)
        try:
            organizations = await client.organizations.getOrganizations(
                total_pages="all"
            )
        except APIError as err:
            if is_auth_error(err):
                return {}, "invalid_auth"
            LOGGER.debug("Could not connect to the Meraki Dashboard API: %s", err)
            return {}, "cannot_connect"
        except Exception:  # noqa: BLE001
            LOGGER.exception("Unexpected error while validating the API key")
            return {}, "unknown"
        finally:
            await async_close_client(client)
        return {org["id"]: org.get("name") or org["id"] for org in organizations}, None

    @staticmethod
    def async_get_options_flow(
        config_entry: MerakiConfigEntry,  # noqa: ARG004
    ) -> MerakiOptionsFlow:
        """Return the options flow handler."""
        return MerakiOptionsFlow()


class MerakiOptionsFlow(OptionsFlow):
    """Let the user restrict the integration to a subset of networks."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which networks to include and which clients to track."""
        errors: dict[str, str] = {}
        if user_input is not None:
            vlans = user_input.get(CONF_CLIENT_VLANS) or []
            if all(_is_vlan_id(vlan) for vlan in vlans):
                return self.async_create_entry(
                    data={
                        **user_input,
                        CONF_CLIENT_VLANS: sorted(
                            {str(int(str(vlan).strip())) for vlan in vlans}, key=int
                        ),
                    }
                )
            errors[CONF_CLIENT_VLANS] = "invalid_vlan"

        entry: MerakiConfigEntry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        try:
            networks = (
                await entry.runtime_data.client.organizations.getOrganizationNetworks(
                    entry.data[CONF_ORGANIZATION_ID], total_pages="all"
                )
            )
        except APIError as err:
            LOGGER.debug("Could not list networks: %s", err)
            return self.async_abort(reason="cannot_connect")

        # SSIDs with the same name in several networks are one choice; chosen SSIDs
        # that are gone stay, so saving does not drop them.
        ssids = sorted(
            {ssid.name for ssid in entry.runtime_data.data.ssids.values() if ssid.name}
            | set(entry.options.get(CONF_CLIENT_SSIDS) or ()),
            key=str.lower,
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                options_schema(
                    networks, ssids, track_clients=tracks_clients(entry.options)
                ),
                user_input or entry.options,
            ),
            errors=errors,
        )
