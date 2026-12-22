// X4L: Dry Harder - test harness for components/dryer_update ; used by test_esp32.py only.
// Without WEB: the protocol core behind a C interface. With WEB: the /dryer routes behind ESPHome's own
// web_server_base guard (the real .cpp files), with a stand-in for the ESP32's HTTP server.
#include "updater_core.h"

#include <cstdlib>
#include <cstring>
#include <string>

using namespace dryer_update;

typedef void (*bytes_fn)(const uint8_t *, size_t);

struct Host {
  bytes_fn tx, line;
  size_t heap = 200000;   // what alloc may hand out
  int blocks = 0;         // file buffers not yet freed
  uint32_t now = 0;
  UpdaterCore core;
  std::string json;
  Host(bytes_fn t, bytes_fn l) : tx(t), line(l), core(Io{this, &Host::tx_, &Host::line_, &Host::alloc_, &Host::free_}) {}
  static void tx_(void *h, const uint8_t *d, size_t n) { static_cast<Host *>(h)->tx(d, n); }
  static void line_(void *h, const uint8_t *d, size_t n) { static_cast<Host *>(h)->line(d, n); }
  static void *alloc_(void *h, size_t n) {
    Host *s = static_cast<Host *>(h);
    if (n > s->heap)
      return nullptr;
    s->blocks++;
    return std::malloc(n);
  }
  static void free_(void *h, void *p) {
    static_cast<Host *>(h)->blocks--;
    std::free(p);
  }
};

#ifndef WEB
extern "C" {
Host *h_new(bytes_fn tx, bytes_fn line) { return new Host(tx, line); }
void h_free(Host *h) { delete h; }
void h_start(Host *h, uint32_t now) { h->core.start(now); }
void h_poll(Host *h, uint32_t now) { h->core.poll(now); }
void h_rx(Host *h, const uint8_t *d, size_t n, uint32_t now) {
  while (n--)
    h->core.rx(*d++, now);
}
void h_heap(Host *h, size_t n) { h->heap = n; }
int h_blocks(Host *h) { return h->blocks; }
const char *h_upload_begin(Host *h, size_t total, uint32_t now) { return h->core.upload_begin(total, now); }
void h_upload_data(Host *h, size_t i, const uint8_t *d, size_t n, uint32_t now) { h->core.upload_data(i, d, n, now); }
const char *h_upload_end(Host *h, uint32_t now) { return h->core.upload_end(now); }
const char *h_install(Host *h, uint32_t crc, uint32_t now) { return h->core.install(crc, now); }
const char *h_cancel(Host *h, uint32_t now) { return h->core.cancel(now); }
const char *h_phase(Host *h) { return UpdaterCore::phase_name(h->core.phase()); }
const char *h_phase_text(Host *h) { return h->core.phase_text(); }
const char *h_message(Host *h) { return h->core.message(); }
const char *h_dryer(Host *h) { return h->core.dryer_version(); }
void h_ask(Host *h) { h->core.ask_version(); }
int h_result(Host *h) { return (int) h->core.result(); }
int h_waiting(Host *h) { return h->core.waiting_reason(); }
int h_progress(Host *h) { return h->core.progress(); }
int h_paused(Host *h) { return h->core.commands_paused(); }
uint32_t h_crc(const uint8_t *d, size_t n) { return fw_crc(d, n); }
}

#else  // ---------------------------------------------------------------- WEB
#include "web.h"
#include <CommonCrypto/CommonDigest.h>
#include <cstdio>

// --- what ESPHome's digest code needs from the chip ---
typedef CC_MD5_CTX md5_context_t;
static void esp_rom_md5_init(md5_context_t *c) { CC_MD5_Init(c); }
static void esp_rom_md5_update(md5_context_t *c, const void *d, size_t n) { CC_MD5_Update(c, d, (CC_LONG) n); }
static void esp_rom_md5_final(uint8_t *out, md5_context_t *c) { CC_MD5_Final(out, c); }
static void format_hex_to(char *out, const uint8_t *d, size_t n) {
  for (size_t i = 0; i < n; i++)
    snprintf(out + 2 * i, 3, "%02x", d[i]);
}
static const char *http_method_str(http_method m) { return m == HTTP_POST ? "POST" : m == HTTP_GET ? "GET" : "OPTIONS"; }
#define ESP_LOGW(tag, ...) ((void) 0)

namespace esphome::web_server_idf {
#include "esphome_auth.inc"   // cut from ESPHome's web_server_idf.cpp by test_esp32.py, unchanged
}

static std::string last_json_of(const UpdaterCore &c) { return make_status_json(c); }

struct WebHost : DryerApi {
  Host host;
  int begins = 0, installs = 0;
  WebHost() : host([](const uint8_t *, size_t) {}, [](const uint8_t *, size_t) {}) {}
  const char *upload_begin(size_t total) override {
    begins++;
    return host.core.upload_begin(total, host.now);
  }
  void upload_data(size_t i, const uint8_t *d, size_t n) override { host.core.upload_data(i, d, n, host.now); }
  const char *upload_end() override { return host.core.upload_end(host.now); }
  const char *install(uint32_t crc) override {
    const char *e = host.core.install(crc, host.now);
    if (!e)
      installs++;
    return e;
  }
  const char *cancel() override { return host.core.cancel(host.now); }
  std::string status_json() override { return last_json_of(host.core); }
};

static WebHost *app;
static esphome::web_server_base::WebServerBase *base;
static const uint8_t PAGE[] = "<!DOCTYPE html>test page";

extern "C" {
void w_init(const char *user, const char *password) {
  app = new WebHost();
  base = new esphome::web_server_base::WebServerBase();
  esphome::web_server_base::global_web_server_base = base;
  base->set_auth_username(strdup(user));
  base->set_auth_password(strdup(password));
  base->init();
  base->add_handler(new DryerWeb(app, PAGE, sizeof PAGE - 1));
}
// headers: "Name: value\n..."; returns the status code (0 = no handler), the body in out
int w_request(int method, const char *url, const char *headers, const uint8_t *body, size_t len, char *out,
              size_t out_len, int cut_after) {
  AsyncWebServerRequest req;
  req.method_ = (http_method) method;
  req.url_ = url;
  req.content_len_ = len;
  for (const char *p = headers; *p;) {
    const char *e = strchr(p, '\n');
    std::string line(p, e);
    size_t c = line.find(": ");
    req.headers_.push_back({line.substr(0, c), line.substr(c + 2)});
    p = e + 1;
  }
  AsyncWebHandler *handler = nullptr;
  for (auto *h : base->get_server()->handlers_)
    if (h->canHandle(&req)) {
      handler = h;
      break;
    }
  if (!handler)
    return 0;
  // as AsyncWebServer::handle_raw_body_: the body in 1460 byte pieces, then the request
  if (method == HTTP_POST && len) {
    std::string copy((const char *) body, len);
    for (size_t i = 0; i < len; i += 1460) {
      size_t n = len - i < 1460 ? len - i : 1460;
      if (cut_after >= 0 && (int) i >= cut_after)
        return -1;   // the browser went away: handleRequest is never called
      handler->handleBody(&req, (uint8_t *) &copy[i], n, i, len);
    }
  }
  handler->handleRequest(&req);
  snprintf(out, out_len, "%s", req.sent_body_.c_str());
  return req.sent_code_;
}
int w_begins() { return app->begins; }
int w_installs() { return app->installs; }
int w_blocks() { return app->host.blocks; }
void w_time(uint32_t now) {
  app->host.now = now;
  app->host.core.poll(now);
}
}
#endif
