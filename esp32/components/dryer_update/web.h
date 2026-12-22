// X4L: Dry Harder - MIT license (see LICENSE)
// The /dryer routes. Registered with WebServerBase::add_handler(), which puts ESPHome's own guard
// (the web_server login and origin check) in front of every one of them.
#pragma once
#include "esphome/components/web_server_base/web_server_base.h"
#include "updater_core.h"

#include <string>

namespace dryer_update {

// What the routes need. The component locks around the core; the Mac test calls the core directly.
class DryerApi {
 public:
  virtual const char *upload_begin(size_t total) = 0;   // nullptr, or a message
  virtual void upload_data(size_t index, const uint8_t *data, size_t len) = 0;
  virtual const char *upload_end() = 0;
  virtual const char *install(uint32_t crc) = 0;
  virtual const char *cancel() = 0;
  virtual std::string status_json() = 0;
};

std::string make_status_json(const UpdaterCore &core);

class DryerWeb : public AsyncWebHandler {
 public:
  DryerWeb(DryerApi *api, const uint8_t *page, size_t page_len) : api_(api), page_(page), page_len_(page_len) {}

  bool canHandle(AsyncWebServerRequest *request) const override;
  void handleRequest(AsyncWebServerRequest *request) override;
  void handleBody(AsyncWebServerRequest *request, uint8_t *data, size_t len, size_t index, size_t total) override;
  bool isRequestHandlerTrivial() const override { return false; }

 protected:
  DryerApi *api_;
  const uint8_t *page_;
  size_t page_len_;
  const AsyncWebServerRequest *body_of_ = nullptr;   // the request whose body is the upload
  const char *body_error_ = nullptr;

  bool from_our_page_(AsyncWebServerRequest *request) const;
  void reply_(AsyncWebServerRequest *request, int code, const std::string &json);
  void result_(AsyncWebServerRequest *request, const char *error);
};

}  // namespace dryer_update
