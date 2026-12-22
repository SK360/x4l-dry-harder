// X4L: Dry Harder - MIT license (see LICENSE)
// ESPHome wrapper around updater_core: owns the dryer's UART, serves /dryer, publishes to Home Assistant.
#pragma once
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/components/uart/uart.h"
#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/helpers.h"

#include "updater_core.h"
#include "web.h"

#include <string>
#include <vector>

namespace dryer_update {

class DryerUpdate : public esphome::Component, public esphome::uart::UARTDevice, public DryerApi {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return esphome::setup_priority::AFTER_WIFI; }

  void set_page(const uint8_t *page, size_t len) { this->page_ = page, this->page_len_ = len; }
  void set_state_sensor(esphome::text_sensor::TextSensor *s) { this->state_sensor_ = s; }
  void set_result_sensor(esphome::text_sensor::TextSensor *s) { this->result_sensor_ = s; }
  void set_progress_sensor(esphome::sensor::Sensor *s) { this->progress_sensor_ = s; }
  // every line of text from the dryer, never the updater's binary messages
  esphome::Trigger<std::vector<uint8_t>> *get_line_trigger() { return &this->line_trigger_; }

  // The one switch: while true, nothing else may send to the dryer.
  bool commands_paused() {
    esphome::LockGuard lock(this->mutex_);
    return this->core_.commands_paused();
  }

  // Asks the dryer which firmware it runs. The answer comes through on_line, like its startup line.
  void ask_version() {
    esphome::LockGuard lock(this->mutex_);
    this->core_.ask_version();
  }

  // DryerApi: called from the web server's task
  const char *upload_begin(size_t total) override;
  void upload_data(size_t index, const uint8_t *data, size_t len) override;
  const char *upload_end() override;
  const char *install(uint32_t crc) override;
  const char *cancel() override;
  std::string status_json() override;

 protected:
  static void tx_(void *self, const uint8_t *data, size_t len);
  static void line_(void *self, const uint8_t *data, size_t len);
  static void *alloc_(void *self, size_t len);
  static void release_(void *self, void *p);

  UpdaterCore core_{Io{this, &DryerUpdate::tx_, &DryerUpdate::line_, &DryerUpdate::alloc_, &DryerUpdate::release_}};
  esphome::Mutex mutex_;   // the core is used by the main loop and by the web server's task
  std::vector<std::vector<uint8_t>> lines_;
  const uint8_t *page_ = nullptr;
  size_t page_len_ = 0;
  esphome::Trigger<std::vector<uint8_t>> line_trigger_;
  esphome::text_sensor::TextSensor *state_sensor_ = nullptr, *result_sensor_ = nullptr;
  esphome::sensor::Sensor *progress_sensor_ = nullptr;
  std::string shown_state_, shown_result_;
  int shown_progress_ = -1;
};

}  // namespace dryer_update
