// X4L: Dry Harder - MIT license (see LICENSE)
#include "dryer_update.h"

#include "esphome/core/defines.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

#include <esp_heap_caps.h>
#include <cstdlib>

#ifndef USE_WEBSERVER_AUTH
#error "dryer_update needs a login: add 'auth:' under 'web_server:'"
#endif

namespace dryer_update {

static const char *const TAG = "dryer_update";
static constexpr size_t HEAP_LEFT = 32 * 1024;   // kept free for Wi-Fi, the API and the web server

using esphome::LockGuard;
using esphome::millis;

void DryerUpdate::tx_(void *self, const uint8_t *data, size_t len) {
  static_cast<DryerUpdate *>(self)->write_array(data, len);
}
// called inside the lock: the lines go out after it is released, so the YAML may call us back
void DryerUpdate::line_(void *self, const uint8_t *data, size_t len) {
  static_cast<DryerUpdate *>(self)->lines_.emplace_back(data, data + len);
}
void *DryerUpdate::alloc_(void *, size_t len) {
  size_t free_now = heap_caps_get_free_size(MALLOC_CAP_8BIT);
  size_t block = heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);
  void *p = (free_now >= len + HEAP_LEFT && block >= len) ? std::malloc(len) : nullptr;
  ESP_LOGD(TAG, "Upload of %u bytes: %u free, largest block %u: %s", (unsigned) len, (unsigned) free_now,
           (unsigned) block, p ? "held in memory" : "no room");
  return p;
}
void DryerUpdate::release_(void *, void *p) { std::free(p); }

void DryerUpdate::setup() {
  {
    LockGuard lock(this->mutex_);
    this->core_.start(millis());
  }
  auto *web = new DryerWeb(this, this->page_, this->page_len_);   // NOLINT: lives for ever
  // add_handler() puts the web_server login and origin check in front of it
  esphome::web_server_base::global_web_server_base->add_handler(web);
}

void DryerUpdate::loop() {
  std::vector<std::vector<uint8_t>> lines;
  std::string state, result;
  int progress;
  {
    LockGuard lock(this->mutex_);
    uint8_t buf[128];
    for (int i = 0; i < 4; i++) {
      size_t n = this->available();
      if (!n)
        break;
      if (n > sizeof buf)
        n = sizeof buf;
      if (!this->read_array(buf, n))
        break;
      uint32_t now = millis();
      for (size_t k = 0; k < n; k++)
        this->core_.rx(buf[k], now);
    }
    this->core_.poll(millis());
    lines.swap(this->lines_);
    state = this->core_.phase_text();
    result = this->core_.message();
    progress = this->core_.progress();
  }
  for (auto &line : lines) {
    int n = line.size();
    while (n && (line[n - 1] == '\n' || line[n - 1] == '\r'))
      n--;
    if (n)
      ESP_LOGD(TAG, "<<< %.*s", n, (const char *) line.data());
    this->line_trigger_.trigger(line);
  }
  if (this->state_sensor_ && state != this->shown_state_) {
    this->shown_state_ = state;
    this->state_sensor_->publish_state(state);
    ESP_LOGI(TAG, "%s", state.c_str());
  }
  if (this->result_sensor_ && result != this->shown_result_) {
    this->shown_result_ = result;
    this->result_sensor_->publish_state(result);
    if (!result.empty())
      ESP_LOGI(TAG, "%s", result.c_str());
  }
  if (this->progress_sensor_ && progress != this->shown_progress_ &&
      (progress >= this->shown_progress_ + 5 || progress < this->shown_progress_ || progress == 100 ||
       this->shown_progress_ < 0)) {
    this->shown_progress_ = progress;
    this->progress_sensor_->publish_state(progress);
  }
}

void DryerUpdate::dump_config() {
  ESP_LOGCONFIG(TAG, "Dryer update: page at /dryer (web_server login required)");
}

const char *DryerUpdate::upload_begin(size_t total) {
  LockGuard lock(this->mutex_);
  return this->core_.upload_begin(total, millis());
}
void DryerUpdate::upload_data(size_t index, const uint8_t *data, size_t len) {
  LockGuard lock(this->mutex_);
  this->core_.upload_data(index, data, len, millis());
}
const char *DryerUpdate::upload_end() {
  LockGuard lock(this->mutex_);
  return this->core_.upload_end(millis());
}
const char *DryerUpdate::install(uint32_t crc) {
  LockGuard lock(this->mutex_);
  return this->core_.install(crc, millis());
}
const char *DryerUpdate::cancel() {
  LockGuard lock(this->mutex_);
  return this->core_.cancel(millis());
}
std::string DryerUpdate::status_json() {
  LockGuard lock(this->mutex_);
  return make_status_json(this->core_);
}

}  // namespace dryer_update
