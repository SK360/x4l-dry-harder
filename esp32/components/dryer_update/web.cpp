// X4L: Dry Harder - MIT license (see LICENSE)
#include "web.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace dryer_update {

namespace {
std::string quoted(const char *s) {
  std::string out = "\"";
  for (; *s; s++) {
    unsigned char c = *s;
    if (c == '"' || c == '\\') {
      out += '\\';
      out += (char) c;
    } else if (c < 32 || c >= 127) {
      out += '?';
    } else {
      out += (char) c;
    }
  }
  return out + "\"";
}
const char *flag(bool b) { return b ? "true" : "false"; }
}  // namespace

std::string make_status_json(const UpdaterCore &core) {
  static const char *const RESULT[] = {"none", "ok", "failed", "unsure"};
  const FileInfo &f = core.file();
  char num[64];
  std::string j;
  j.reserve(700);
  j += "{\"phase\":" + quoted(UpdaterCore::phase_name(core.phase()));
  j += ",\"text\":" + quoted(core.phase_text());
  j += ",\"message\":" + quoted(core.message());
  j += ",\"result\":" + quoted(RESULT[(int) core.result()]);
  snprintf(num, sizeof num, ",\"progress\":%d,\"waiting\":%d", core.progress(), core.waiting_reason());
  j += num;
  j += ",\"dryer\":" + quoted(core.dryer_version());
  j += ",\"can_upload\":";
  j += flag(core.can_upload());
  j += ",\"can_install\":";
  j += flag(core.can_install());
  j += ",\"can_cancel\":";
  j += flag(core.can_cancel());
  j += ",\"file\":";
  if (f.ready) {
    j += "{\"version\":" + quoted(f.version);
    snprintf(num, sizeof num, ",\"size\":%u,\"crc\":\"%08X\",\"relearn\":%u}", (unsigned) f.len, (unsigned) f.crc,
             f.relearn);
    j += num;
  } else {
    j += "null";
  }
  return j + "}";
}

bool DryerWeb::canHandle(AsyncWebServerRequest *request) const {
  char buf[AsyncWebServerRequest::URL_BUF_SIZE];
  request->url_to(buf);
  return !strcmp(buf, "/dryer") || !strncmp(buf, "/dryer/", 7);
}

// A change must be a POST carrying our header (another site's page can't add one without being asked),
// and, if a browser says where it comes from, it must be from this device.
bool DryerWeb::from_our_page_(AsyncWebServerRequest *request) const {
  if (request->method() != HTTP_POST)
    return false;
  char mark[16];
  size_t n = request->get_header_to("X-Dryer", mark);
  if (n != 5 || memcmp(mark, "dryer", 5))
    return false;
  char origin[esphome::web_server_base::MAX_ORIGIN_LENGTH + 1];
  size_t origin_len = request->get_header_to("Origin", origin);
  if (origin_len == 0)
    return true;   // not a browser (the kit's own command)
  if (origin_len == SIZE_MAX)
    return false;
  char host[esphome::web_server_base::MAX_ORIGIN_LENGTH + 1];
  size_t host_len = request->get_header_to("Host", host);
  if (host_len == SIZE_MAX)
    host_len = 0;
  return esphome::web_server_base::is_origin_allowed(origin, origin_len, host, host_len, nullptr);
}

void DryerWeb::reply_(AsyncWebServerRequest *request, int code, const std::string &json) {
  AsyncWebServerResponse *r = request->beginResponse(code, "application/json", json);
  r->addHeader("Cache-Control", "no-store");
  request->send(r);
}
void DryerWeb::result_(AsyncWebServerRequest *request, const char *error) {
  if (error)
    this->reply_(request, 409, std::string("{\"ok\":false,\"error\":") + quoted(error) + "}");
  else
    this->reply_(request, 200, "{\"ok\":true}");
}

void DryerWeb::handleBody(AsyncWebServerRequest *request, uint8_t *data, size_t len, size_t index, size_t total) {
  char url[AsyncWebServerRequest::URL_BUF_SIZE];
  request->url_to(url);
  if (strcmp(url, "/dryer/upload") || !this->from_our_page_(request))
    return;   // handleRequest says why
  if (index == 0) {
    this->body_of_ = request;
    this->body_error_ = this->api_->upload_begin(total);   // refuses a wrong size before storing anything
  }
  if (this->body_of_ == request && !this->body_error_)
    this->api_->upload_data(index, data, len);
}

void DryerWeb::handleRequest(AsyncWebServerRequest *request) {
  char url[AsyncWebServerRequest::URL_BUF_SIZE];
  request->url_to(url);
  const bool body_is_ours = this->body_of_ == request;
  this->body_of_ = nullptr;

  if (request->method() == HTTP_GET) {
    if (!strcmp(url, "/dryer") || !strcmp(url, "/dryer/")) {
      AsyncWebServerResponse *r = request->beginResponse(200, "text/html; charset=utf-8", this->page_, this->page_len_);
      r->addHeader("Cache-Control", "no-store");
      r->addHeader("X-Frame-Options", "DENY");   // no other page may put the Install button in a frame
      request->send(r);
    } else if (!strcmp(url, "/dryer/status")) {
      this->reply_(request, 200, this->api_->status_json());
    } else {
      request->send(404);
    }
    return;
  }
  if (!this->from_our_page_(request)) {
    this->reply_(request, 403, "{\"ok\":false,\"error\":\"Refused: this request didn't come from the dryer page.\"}");
    return;
  }
  if (!strcmp(url, "/dryer/upload")) {
    if (!body_is_ours)
      this->result_(request, "Nothing was received. Choose the file and try again.");
    else
      this->result_(request, this->body_error_ ? this->body_error_ : this->api_->upload_end());
  } else if (!strcmp(url, "/dryer/install")) {
    // the CRC of the file the user was looking at when they pressed Install
    std::string text = request->arg("crc");
    char *end = nullptr;
    unsigned long crc = strtoul(text.c_str(), &end, 16);
    if (text.size() != 8 || end != text.c_str() + 8)
      this->result_(request, "Press Install on the page again.");
    else
      this->result_(request, this->api_->install((uint32_t) crc));
  } else if (!strcmp(url, "/dryer/cancel")) {
    this->result_(request, this->api_->cancel());
  } else {
    request->send(404);
  }
}

}  // namespace dryer_update
