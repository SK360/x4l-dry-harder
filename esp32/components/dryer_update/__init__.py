# X4L: Dry Harder - MIT license (see LICENSE)
"""ESPHome external component: wireless firmware updates for the dryer, page at /dryer."""
from pathlib import Path

from esphome import automation
import esphome.codegen as cg
from esphome.components import sensor, text_sensor, uart, web_server_base
import esphome.config_validation as cv
from esphome.const import CONF_ID, ENTITY_CATEGORY_DIAGNOSTIC, UNIT_PERCENT
import esphome.final_validate as fv

DEPENDENCIES = ["uart", "web_server"]
AUTO_LOAD = ["web_server_base", "sensor", "text_sensor"]

ns = cg.global_ns.namespace("dryer_update")
DryerUpdate = ns.class_("DryerUpdate", cg.Component, uart.UARTDevice)

CONF_ON_LINE = "on_line"
CONF_STATE = "state"
CONF_LAST_RESULT = "last_result"
CONF_PROGRESS = "progress"
CONF_PAGE_ID = "page_id"


def _web_clients(config):
    web_server_base.add_httpd_clients(1, "dryer_update")  # an open /dryer page
    return config


CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(DryerUpdate),
            cv.GenerateID(CONF_PAGE_ID): cv.declare_id(cg.uint8),
            cv.Optional(CONF_ON_LINE): automation.validate_automation(single=True),
            cv.Optional(CONF_STATE): text_sensor.text_sensor_schema(
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC, icon="mdi:update"
            ),
            cv.Optional(CONF_LAST_RESULT): text_sensor.text_sensor_schema(
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC, icon="mdi:clipboard-check-outline"
            ),
            cv.Optional(CONF_PROGRESS): sensor.sensor_schema(
                unit_of_measurement=UNIT_PERCENT,
                accuracy_decimals=0,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
                icon="mdi:progress-upload",
            ),
        }
    )
    .extend(uart.UART_DEVICE_SCHEMA)
    .extend(cv.COMPONENT_SCHEMA),
    cv.only_on_esp32,
    _web_clients,
)


def _final_validate(config):
    full = fv.full_config.get()
    if "auth" not in full.get("web_server", {}):
        raise cv.Invalid(
            "dryer_update needs a login: add 'auth:' with a username and password under 'web_server:'. "
            "Without it anyone on your network could replace the dryer's firmware."
        )
    for bus in full.get("uart", []):
        if bus.get("debug", {}).get("dummy_receiver"):
            raise cv.Invalid(
                "dryer_update reads the dryer's serial port itself. Remove the 'debug:' block (with "
                "'dummy_receiver: true') from 'uart:' and move its lambda under 'dryer_update: on_line:'."
            )
    uart.final_validate_device_schema(
        "dryer_update", baud_rate=115200, require_tx=True, require_rx=True
    )(config)
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    await uart.register_uart_device(var, config)

    page = (Path(__file__).parent / "page.html").read_bytes()
    array = cg.progmem_array(config[CONF_PAGE_ID], list(page))
    cg.add(var.set_page(array, len(page)))

    if CONF_ON_LINE in config:
        await automation.build_automation(
            var.get_line_trigger(),
            [(cg.std_vector.template(cg.uint8), "bytes")],
            config[CONF_ON_LINE],
        )
    if CONF_STATE in config:
        cg.add(var.set_state_sensor(await text_sensor.new_text_sensor(config[CONF_STATE])))
    if CONF_LAST_RESULT in config:
        cg.add(var.set_result_sensor(await text_sensor.new_text_sensor(config[CONF_LAST_RESULT])))
    if CONF_PROGRESS in config:
        cg.add(var.set_progress_sensor(await sensor.new_sensor(config[CONF_PROGRESS])))
