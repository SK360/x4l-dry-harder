// X4L: Dry Harder - MIT license (see LICENSE)
//
// How it behaves (the rules, in one place):
//  * Nothing is sent to the updater for an upload. INSTALL needs install() for that file's CRC.
//  * Any abort before INSTALL sends LEAVE, except when the dryer has no working firmware.
//  * HELLO is never sent without end to an updater that answers:
//      - waiting because new firmware failed (3) or SET was held (2), and no Install press:
//        HELLO every 10 s for HOLD_MS; an upload gives a fresh HOLD_MS, never past HOLD_MAX_MS
//        from when it was found. Then LEAVE.
//      - no working firmware (4): no HELLO at all after the first answer (it waits by itself).
//      - asked (1) with nothing to do (the ESP32 restarted): LEAVE at once.
//  * A silent dryer (nothing heard for a few seconds) is probed with HELLO (3 sends) every 45 s.
//    45 s is longer than the updater's 30 s patience, so even if its answers never reach us it
//    starts the firmware between probes; and shorter than the 60 s it waits with reason 3.
#include "updater_core.h"

#include <cstdio>
#include <cstring>

namespace dryer_update {

namespace {
// How the firmware's startup line begins: now, and before it was renamed (version "V8.8(b) ...").
constexpr char NAME[] = "X4L Dry Harder ", OLD_NAME[] = "FauxPi ";
constexpr uint32_t ANSWER_MS = 1000;       // resend after this (update-format.md)
constexpr uint8_t SENDS = 9;               // the first send and up to 8 resends
constexpr uint8_t PROBE_SENDS = 3;
constexpr uint32_t SETTLE_MS = 3500;       // a command in flight has finished its 3 tries by then
constexpr uint32_t LU1_REPLY_MS = 1500;
constexpr uint32_t AFTER_LU1_MS = 100;
constexpr uint32_t SILENT_MS = 7000;       // status lines come every 2 s
constexpr uint32_t SILENT_AT_START_MS = 5000;
constexpr uint32_t PROBE_MS = 45000;
constexpr uint32_t HELLO_EVERY_MS = 10000;
constexpr uint32_t HOLD_MS = 180000;
constexpr uint32_t HOLD_MAX_MS = 600000;
constexpr uint32_t NEW_SILENT_MS = 20000;  // after INSTALL: first probe
constexpr uint32_t NEW_GIVE_UP_MS = 300000;
constexpr uint32_t LEAVE_BACK_MS = 8000;   // after LEAVE: wait for the firmware to talk
constexpr uint32_t ANSWER_LIMIT_MS = 60000;  // new firmware must answer !LU0 within this
// !LU0 says whether the firmware is on trial (2) or not (1). Asked again this often until it has passed.
constexpr uint32_t TRIAL_ASK_MS = 5000;
// The dryer records "passed" a minute after starting at the earliest. "Not on trial" before this, with no
// "on trial" heard since INSTALL, means the install never happened.
constexpr uint32_t TOO_SOON_MS = 45000;
constexpr uint32_t START_GAP_MS = 6000;    // status lines resuming after this = a new start
constexpr uint32_t FILE_KEPT_MS = 900000;  // a checked file nobody installs is dropped
constexpr uint32_t UPLOAD_STALL_MS = 30000;
constexpr uint32_t LINE_IDLE_MS = 100;     // as ESPHome's uart debugger: a line without an end
constexpr size_t LINE_CAP = 150;

const char LU0[] = "!LU0*29\n";
const char LV0[] = "!LV0*2A\n";
const char LU1[] = "!LU1*28\n";

uint32_t get32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t) p[3] << 24; }
void put32(uint8_t *p, uint32_t v) {
  p[0] = v, p[1] = v >> 8, p[2] = v >> 16, p[3] = v >> 24;
}
// true once `at` has passed (works across the clock wrapping)
bool reached(uint32_t now, uint32_t at) { return (int32_t) (now - at) >= 0; }

const char *find(const char *s, size_t n, const char *what) {
  size_t m = strlen(what);
  for (size_t i = 0; i + m <= n; i++)
    if (!memcmp(s + i, what, m))
      return s + i;
  return nullptr;
}
}  // namespace

// CRC-32/MPEG-2, four bits at a time
uint32_t fw_crc(const uint8_t *data, size_t len, uint32_t c) {
  static const uint32_t T[16] = {0x00000000, 0x04C11DB7, 0x09823B6E, 0x0D4326D9, 0x130476DC, 0x17C56B6B,
                                 0x1A864DB2, 0x1E475005, 0x2608EDB8, 0x22C9F00F, 0x2F8AD6D6, 0x2B4BCB61,
                                 0x350C9B64, 0x31CD86D3, 0x3C8EA00A, 0x384FBDBD};
  while (len--) {
    c ^= (uint32_t) *data++ << 24;
    c = (c << 4) ^ T[c >> 28];
    c = (c << 4) ^ T[c >> 28];
  }
  return c;
}

/* ================= small things ================= */
const char *UpdaterCore::phase_name(Phase p) {
  static const char *const N[] = {"idle",   "found",   "settle",  "ask",      "hello", "begin", "data",
                                  "finish", "install", "leaving", "wait_new", "trial", "done",  "failed"};
  return N[(int) p];
}

const char *UpdaterCore::phase_text() const {
  switch (this->phase_) {
    case Phase::IDLE:
      return this->file_.ready ? "File checked, ready to install" : "Idle";
    case Phase::FOUND:
      return this->reason_ == 3   ? "The new firmware failed to start: the dryer is waiting for a file"
             : this->reason_ == 4 ? "The dryer has no working firmware: it needs a file"
             : this->reason_ == 2 ? "SET was held: the dryer is waiting for a file"
                                  : "The dryer's updater is waiting";
    case Phase::SETTLE:
      return "Getting ready";
    case Phase::ASK:
      return "Asking the dryer to update";
    case Phase::HELLO:
      return "Talking to the dryer's updater";
    case Phase::BEGIN:
      return "Starting the transfer";
    case Phase::DATA:
      return "Sending the firmware to the dryer";
    case Phase::FINISH:
      return "Dryer is checking what it received";
    case Phase::INSTALL:
      return "Telling the dryer to install";
    case Phase::LEAVING:
      return "Stopping: the dryer is going back to its firmware";
    case Phase::WAIT_NEW:
      return "Installing. Leave the dryer powered";
    case Phase::TRIAL:
      return "Testing the new firmware (one to two minutes)";
    case Phase::DONE:
      return this->result_ == Result::UNSURE ? "Finished, but check the version" : "Update finished";
    case Phase::FAILED:
      return "Update failed";
  }
  return "";
}

bool UpdaterCore::session_() const {
  return this->phase_ >= Phase::SETTLE && this->phase_ <= Phase::TRIAL;
}
bool UpdaterCore::commands_paused() const {
  if (this->phase_ == Phase::TRIAL)
    return !this->answered_;
  return this->phase_ == Phase::FOUND || this->session_();
}
bool UpdaterCore::can_upload() const { return !this->session_(); }
bool UpdaterCore::can_install() const { return this->file_.ready && !this->uploading_ && !this->session_(); }
bool UpdaterCore::can_cancel() const {
  if (this->phase_ >= Phase::SETTLE && this->phase_ <= Phase::FINISH)
    return true;
  return (this->phase_ == Phase::FOUND && this->reason_ != 4) || (!this->session_() && this->file_.ready);
}
int UpdaterCore::waiting_reason() const { return this->phase_ == Phase::FOUND ? this->reason_ : 0; }

int UpdaterCore::progress() const {
  if (this->phase_ == Phase::DATA && this->file_.len)
    return (int) (this->offset_ * 100u / this->file_.len);
  if (this->phase_ == Phase::FINISH || this->phase_ == Phase::INSTALL || this->phase_ == Phase::WAIT_NEW ||
      this->phase_ == Phase::TRIAL || this->phase_ == Phase::DONE)
    return 100;
  return 0;
}

void UpdaterCore::set_phase_(Phase p) {
  this->phase_ = p;
  this->phase_ms_ = this->step_ms_ = this->now_;
  if (p == Phase::WAIT_NEW)
    this->status_heard_ = false;   // the next status line is a new start, however soon it comes
}
void UpdaterCore::set_message_(Result r, const char *msg) {
  this->result_ = r;
  snprintf(this->message_, sizeof this->message_, "%s", msg);
}
void UpdaterCore::free_file_() {
  if (this->buf_)
    this->io_.release(this->io_.ctx, this->buf_);
  this->buf_ = nullptr;
  this->buf_total_ = this->buf_got_ = 0;
  this->uploading_ = false;
  this->file_.ready = false;
  this->approved_ = false;
}

void UpdaterCore::start(uint32_t now) {
  this->now_ = now;
  this->last_text_ms_ = now;
  this->next_probe_ms_ = now;
}

/* ================= upload ================= */
const char *UpdaterCore::upload_begin(size_t total, uint32_t now) {
  this->now_ = now;
  if (this->session_())
    return "An update is running. Wait for it to finish.";
  this->free_file_();
  if (total > MAX_FILE)
    return "This file is too big to be a dryer update.";
  if (total < HEADER_LEN + 4)
    return "This file is too short: it is cut off, or not a dryer update file.";
  this->buf_ = (uint8_t *) this->io_.alloc(this->io_.ctx, total);
  if (!this->buf_)
    return "The ESP32 doesn't have enough free memory right now. Restart it and try again.";
  this->buf_total_ = total;
  this->uploading_ = true;
  this->upload_gap_ = false;
  this->upload_ms_ = now;
  if (this->phase_ == Phase::DONE || this->phase_ == Phase::FAILED)
    this->phase_ = Phase::IDLE;
  this->set_message_(Result::NONE, "");
  return nullptr;
}

void UpdaterCore::upload_data(size_t index, const uint8_t *data, size_t len, uint32_t now) {
  this->now_ = now;
  if (!this->uploading_)
    return;
  this->upload_ms_ = now;
  if (index != this->buf_got_ || len > this->buf_total_ - this->buf_got_) {
    this->upload_gap_ = true;
    return;
  }
  memcpy(this->buf_ + index, data, len);
  this->buf_got_ += len;
}

const char *UpdaterCore::upload_end(uint32_t now) {
  this->now_ = now;
  if (!this->uploading_)
    return "Nothing was received. Choose the file and try again.";
  this->uploading_ = false;
  const uint8_t *h = this->buf_;
  const char *bad = nullptr;
  if (this->upload_gap_ || this->buf_got_ != this->buf_total_) {
    bad = "The upload was interrupted. Try again.";
  } else if (memcmp(h, "FPUP", 4) || h[4] != 1 || h[5] != 0 || h[6] != 64 || h[7] != 0) {
    bad = "This isn't a dryer update file (or it is from a newer version than this ESP32).";
  } else if (get32(h + 60) != fw_crc(h, 60) || h[55] != 0) {
    bad = "The file is damaged (its header doesn't match). Make it again.";
  } else {
    uint32_t len = get32(h + 20);
    if (!len || (len & 3))
      bad = "The file is damaged (bad length). Make it again.";
    else if (len > MAX_FIRMWARE)
      bad = "The firmware in this file is too long for the dryer.";
    else if (this->buf_total_ < HEADER_LEN + len)
      bad = "The file is cut off. Copy or make it again.";
    else if (this->buf_total_ > HEADER_LEN + len)
      bad = "The file has extra bytes at the end. Make it again.";
    else if (fw_crc(h + HEADER_LEN, len) != get32(h + 24))
      bad = "The file is damaged (its firmware doesn't match its checksum). Make it again.";
    else if (this->know_board_ && memcmp(h + 8, this->board_, 12))
      bad = "This file was made for a different dryer. Make one from this dryer's own backup.";
    else if (this->know_board_ && get32(h + 28) != this->page0_)
      bad = "This firmware needs a different first page. It can only be installed with the ST-Link.";
  }
  if (bad) {
    this->free_file_();
    return bad;
  }
  this->file_.len = get32(h + 20);
  this->file_.crc = get32(h + 24);
  this->file_.page0 = get32(h + 28);
  memcpy(this->file_.board, h + 8, 12);
  for (int i = 0; i < 24; i++) {
    uint8_t c = h[32 + i];
    this->file_.version[i] = c == 0 ? 0 : (c >= 32 && c < 127 ? (char) c : '?');
    if (!c)
      break;
  }
  this->file_.version[23] = 0;
  this->file_.relearn = h[57] & 3;
  this->file_.ready = true;
  this->upload_ms_ = now;
  if (this->phase_ == Phase::FOUND) {
    uint32_t end = now + HOLD_MS, cap = this->found_ms_ + HOLD_MAX_MS;
    this->hold_end_ms_ = reached(end, cap) ? cap : end;
  }
  return nullptr;
}

/* ================= presses ================= */
const char *UpdaterCore::install(uint32_t crc, uint32_t now) {
  this->now_ = now;
  if (this->session_())
    return "An update is already running.";
  if (!this->file_.ready || this->uploading_)
    return "Choose a file first.";
  if (crc != this->file_.crc)
    return "The file on the ESP32 has changed since this page showed it. Check it and press Install again.";
  this->approved_ = true;
  this->approved_crc_ = crc;
  this->set_message_(Result::NONE, "");
  this->on_trial_ = false;
  this->rewinds_ = this->restarts_begin_ = this->flash_retries_ = this->install_retries_ = 0;
  this->lu1_ok_ = false;
  if (this->phase_ == Phase::FOUND) {
    this->pend_.active = false;
    this->set_phase_(Phase::HELLO);
    this->probing_ = false;   // poll() sends HELLO
  } else {
    this->pend_.active = false;
    this->lu0_want_ = false;
    this->set_phase_(Phase::SETTLE);
  }
  return nullptr;
}

const char *UpdaterCore::cancel(uint32_t now) {
  this->now_ = now;
  if (this->phase_ == Phase::INSTALL || this->phase_ == Phase::WAIT_NEW || this->phase_ == Phase::TRIAL)
    return "Too late to cancel: the dryer is installing.";
  if (this->phase_ == Phase::LEAVING)
    return nullptr;
  if (this->phase_ == Phase::SETTLE) {
    this->fail_("Cancelled. The dryer was not touched.");
  } else if (this->session_()) {
    this->abort_("Cancelled. The dryer's firmware was not changed.");
  } else if (this->phase_ == Phase::FOUND && this->reason_ != 4) {
    this->free_file_();
    this->set_message_(Result::NONE, "The dryer was told to start its current firmware.");
    this->send_leave_();
  } else {
    this->free_file_();
  }
  return nullptr;
}

/* ================= sending ================= */
void UpdaterCore::send_frame_(uint8_t type, const uint8_t *payload, size_t len, uint8_t max_sends) {
  uint8_t *m = this->out_;
  m[0] = 0xA5, m[1] = 0x5A, m[2] = type, m[3] = ++this->num_, m[4] = len, m[5] = len >> 8;
  if (len && payload != m + 6)
    memcpy(m + 6, payload, len);
  put32(m + 6 + len, fw_crc(m + 2, 4 + len));
  this->pend_ = {true, type, this->num_, 0, max_sends, (uint16_t) (10 + len), 0};
  this->binary_ = true;
  this->text_n_ = 0;
  this->resend_();
}
void UpdaterCore::resend_() {
  this->pend_.sends++;
  this->pend_.sent_ms = this->frame_sent_ms_ = this->now_;
  this->io_.tx(this->io_.ctx, this->out_, this->pend_.len);
}
void UpdaterCore::send_line_(const char *line) {
  this->binary_ = false;
  this->frame_n_ = 0;
  this->io_.tx(this->io_.ctx, (const uint8_t *) line, strlen(line));
}
void UpdaterCore::send_hello_() { this->send_frame_(T_HELLO, nullptr, 0, SENDS); }
void UpdaterCore::send_begin_() {
  this->set_phase_(Phase::BEGIN);
  this->offset_ = 0;
  this->send_frame_(T_BEGIN, this->buf_, HEADER_LEN, SENDS);
}
void UpdaterCore::send_data_() {
  uint32_t n = this->file_.len - this->offset_;
  if (n > 256)
    n = 256;
  uint8_t *p = this->out_ + 6;
  put32(p, this->offset_);
  memcpy(p + 4, this->buf_ + HEADER_LEN + this->offset_, n);
  this->send_frame_(T_DATA, p, 4 + n, SENDS);
}
void UpdaterCore::send_install_() {
  // the one place INSTALL is built: only for the file the user pressed Install on
  if (!this->approved_ || !this->file_.ready || this->approved_crc_ != this->file_.crc) {
    this->abort_("Install was not confirmed for this file.");
    return;
  }
  uint8_t p[4];
  put32(p, this->approved_crc_);
  this->set_phase_(Phase::INSTALL);
  this->send_frame_(T_INSTALL, p, 4, SENDS);
}
void UpdaterCore::send_leave_() {
  this->set_phase_(Phase::LEAVING);
  this->lu1_ok_ = false;   // from here on it means "LEAVE was acknowledged"
  this->send_frame_(T_LEAVE, nullptr, 0, SENDS);
}

/* ================= ending ================= */
void UpdaterCore::finish_(Result r, const char *msg, Phase p) {
  this->pend_.active = false;
  this->free_file_();
  this->set_message_(r, msg);
  this->set_phase_(p);
}
void UpdaterCore::fail_(const char *why) { this->finish_(Result::FAILED, why, Phase::FAILED); }

// Give up before INSTALL has been accepted: the updater, if it is there, is told to leave.
void UpdaterCore::abort_(const char *why) {
  this->approved_ = false;
  if (this->reason_ == 4 && this->know_board_) {   // no firmware to go back to
    this->finish_(Result::FAILED, why, Phase::FOUND);
    return;
  }
  this->set_message_(Result::FAILED, why);
  this->free_file_();
  this->send_leave_();
}

// LEAVE for an updater that has nothing to do; no result to report.
void UpdaterCore::leave_quietly_() {
  this->set_message_(Result::NONE, "");
  this->send_leave_();
}

void UpdaterCore::found_(uint8_t reason) {
  this->reason_ = reason;
  this->lu0_want_ = false;
  if (reason == 1) {
    this->leave_quietly_();
    return;
  }
  this->set_phase_(Phase::FOUND);
  this->found_ms_ = this->now_;
  this->hold_end_ms_ = this->now_ + HOLD_MS;
}

/* ================= receiving: frames ================= */
void UpdaterCore::skip_frame_() {
  size_t i = 1;
  while (i < this->frame_n_ && this->frame_[i] != 0xA5)
    i++;
  this->frame_n_ -= i;
  memmove(this->frame_, this->frame_ + i, this->frame_n_);
}
void UpdaterCore::parse_frames_() {
  uint8_t *b = this->frame_;
  while (this->frame_n_) {
    if (b[0] != 0xA5 || (this->frame_n_ >= 2 && b[1] != 0x5A)) {
      this->skip_frame_();
      continue;
    }
    if (this->frame_n_ < 6)
      return;
    size_t len = b[4] | b[5] << 8;
    if (len > 260) {
      this->skip_frame_();
      continue;
    }
    if (this->frame_n_ < 10 + len)
      return;
    if (get32(b + 6 + len) != fw_crc(b + 2, 4 + len)) {
      this->skip_frame_();
      continue;
    }
    uint8_t payload[24];
    size_t keep = len < sizeof payload ? len : sizeof payload;
    memcpy(payload, b + 6, keep);
    uint8_t type = b[2], num = b[3];
    this->frame_n_ -= 10 + len;
    memmove(b, b + 10 + len, this->frame_n_);
    this->text_n_ = 0;   // the frame's bytes are not text
    this->on_frame_(type, num, payload, len);
  }
}
void UpdaterCore::frame_byte_(uint8_t c) {
  if (this->frame_n_ == sizeof this->frame_)
    this->skip_frame_();
  this->frame_[this->frame_n_++] = c;
  this->frame_ms_ = this->now_;
  this->parse_frames_();
}
void UpdaterCore::on_frame_(uint8_t type, uint8_t num, const uint8_t *p, size_t len) {
  if (!this->pend_.active || num != this->pend_.num)
    return;   // late or repeated answer
  if (!((type == T_INFO && len == 24 && this->pend_.type == T_HELLO) || (type == T_ACK && len == 4) ||
        (type == T_NAK && len == 8)))
    return;
  this->pend_.active = false;
  this->on_answer_(type, p, len);
}

void UpdaterCore::take_info_(const uint8_t *p) {
  this->reason_ = p[2];
  memcpy(this->board_, p + 4, 12);
  this->page0_ = get32(p + 16);
  this->know_board_ = true;
}

void UpdaterCore::on_answer_(uint8_t type, const uint8_t *p, size_t) {
  const uint32_t value = type == T_ACK ? get32(p) : 0;
  const uint8_t nak = type == T_NAK ? p[0] : 0;
  const uint32_t expected = type == T_NAK ? get32(p + 4) : 0;

  if (type == T_INFO) {
    if (p[0] != 1) {
      if (this->session_())
        this->abort_("The dryer's updater speaks a format this ESP32 doesn't know.");
      return;
    }
    this->take_info_(p);
    switch (this->phase_) {
      case Phase::IDLE:
      case Phase::DONE:
      case Phase::FAILED:
        this->found_(this->reason_);
        return;
      case Phase::FOUND:
        return;   // still there
      case Phase::ASK:
      case Phase::HELLO:
        this->set_phase_(Phase::HELLO);
        if (memcmp(this->file_.board, this->board_, 12))
          this->abort_("This file was made for a different dryer. Make one from this dryer's own backup.");
        else if (this->file_.page0 != this->page0_)
          this->abort_("This firmware needs a different first page. It can only be installed with the ST-Link.");
        else
          this->send_begin_();
        return;
      case Phase::WAIT_NEW:
      case Phase::TRIAL: {
        // the updater is back
        if (this->reason_ == 4) {
          this->finish_(Result::FAILED,
                        "The install failed and the dryer has no working firmware. Send the file again.",
                        Phase::FOUND);
        } else if (this->reason_ == 3) {
          this->finish_(Result::FAILED,
                        "The new firmware didn't run properly (3 tries). Send another file, such as the "
                        "previous one.",
                        Phase::FOUND);
          this->found_ms_ = this->now_;
          this->hold_end_ms_ = this->now_ + HOLD_MS;
        } else {
          this->set_message_(Result::FAILED, "The dryer didn't start the install. Its firmware was not changed.");
          this->send_leave_();
        }
        return;
      }
      default:
        return;
    }
  }

  switch (this->phase_) {
    case Phase::BEGIN:
      if (type == T_ACK) {
        this->set_phase_(Phase::DATA);
        this->send_data_();
      } else if (nak == 7 && ++this->flash_retries_ <= 3) {
        this->send_begin_();
      } else {
        this->abort_(nak == 2   ? "The dryer refused the file's header."
                     : nak == 3 ? "The dryer says this file is for a different board."
                     : nak == 4 ? "The dryer says the firmware is too long."
                     : nak == 5 ? "The dryer says this firmware needs a different first page (ST-Link only)."
                     : nak == 7 ? "The dryer can't write its flash memory."
                                : "The dryer refused to start the transfer.");
      }
      return;
    case Phase::DATA:
      if (type == T_ACK) {
        if (value <= this->offset_ || value > this->file_.len || (value != this->file_.len && (value & 255))) {
          this->abort_("The dryer gave an answer that makes no sense.");
          return;
        }
        this->offset_ = value;
      } else if (nak == 7 && expected <= this->offset_ && !(expected & 255) && ++this->flash_retries_ <= 5) {
        this->offset_ = expected;
      } else if (nak == 6 && expected <= this->file_.len && !(expected & 255) && ++this->rewinds_ <= 10) {
        this->offset_ = expected;
      } else if (nak == 1 && ++this->restarts_begin_ <= 2) {
        this->send_begin_();
        return;
      } else {
        this->abort_(nak == 7 ? "The dryer can't write its flash memory." : "The dryer refused the data.");
        return;
      }
      if (this->offset_ >= this->file_.len) {
        this->set_phase_(Phase::FINISH);
        this->send_frame_(T_FINISH, nullptr, 0, SENDS);
      } else {
        this->send_data_();
      }
      return;
    case Phase::FINISH:
      if (type == T_ACK && value == this->file_.len) {
        this->send_install_();
      } else if ((nak == 1 || nak == 7 || nak == 8) && ++this->restarts_begin_ <= 2) {
        this->send_begin_();
      } else {
        this->abort_("What the dryer received doesn't match the file.");
      }
      return;
    case Phase::INSTALL:
      if (type == T_ACK) {
        this->free_file_();
        this->install_ms_ = this->now_;
        this->answered_ = false;
        this->last_text_ms_ = this->now_;
        this->next_probe_ms_ = this->now_ + NEW_SILENT_MS;
        this->set_phase_(Phase::WAIT_NEW);
      } else if (nak == 7 && ++this->install_retries_ <= 3) {
        this->send_install_();
      } else {
        this->abort_("The dryer refused to install.");
      }
      return;
    case Phase::LEAVING:
      if (type == T_ACK) {
        this->step_ms_ = this->now_;   // now wait for the firmware to talk
        this->lu1_ok_ = true;
      } else if (nak == 1) {           // no working firmware after all
        this->reason_ = 4;
        this->set_phase_(Phase::FOUND);
      }
      return;
    default:
      return;
  }
}

// every send of the pending message went unanswered
void UpdaterCore::on_no_answer_() {
  this->pend_.active = false;
  switch (this->phase_) {
    case Phase::FOUND:
      this->set_phase_(Phase::IDLE);   // the updater has gone (power off, or it started the firmware)
      return;
    case Phase::HELLO:
      this->abort_("The dryer's updater didn't answer.");
      return;
    case Phase::BEGIN:
    case Phase::DATA:
    case Phase::FINISH:
      this->abort_("The dryer stopped answering. Check its power and the serial wires, then try again.");
      return;
    case Phase::INSTALL:
      // It may have taken the message and be installing: only evidence will tell.
      this->free_file_();
      this->install_ms_ = this->now_;
      this->answered_ = false;
      this->last_text_ms_ = this->now_;
      this->next_probe_ms_ = this->now_ + NEW_SILENT_MS;
      this->set_phase_(Phase::WAIT_NEW);
      return;
    case Phase::LEAVING:
      this->set_phase_(Phase::FAILED);
      if (this->result_ == Result::NONE)
        this->set_phase_(Phase::IDLE);
      return;
    default:
      return;
  }
}

/* ================= receiving: text ================= */
void UpdaterCore::text_byte_(uint8_t c) {
  this->text_[this->text_n_++] = (char) c;
  this->text_ms_ = this->now_;
  if (c == '\n' || this->text_n_ >= LINE_CAP)
    this->end_line_();
}
void UpdaterCore::end_line_() {
  size_t n = this->text_n_;
  this->text_n_ = 0;
  this->text_[n] = 0;
  if (n)
    this->on_text_(this->text_, n);
}
void UpdaterCore::on_text_(const char *s, size_t n) {
  const char *status = find(s, n, "FP L run=");
  if (!status)
    status = find(s, n, "FP R run=");
  const char *boot = find(s, n, NAME);
  if (!boot)
    boot = find(s, n, OLD_NAME);
  if (!boot)
    boot = find(s, n, "Software version:");
  const char *mark = status ? status : boot;
  if (this->binary_) {
    if (!mark)
      return;   // updater traffic: never passed on
    n -= mark - s;
    s = mark;
    this->binary_ = false;
    this->frame_n_ = 0;
  }
  if (find(s, n, "FPR LU")) {   // the answers to our own questions stay here
    this->on_reply_(find(s, n, "FPR LU"));
    return;
  }
  if (find(s, n, "FPR LV")) {
    this->lv0_want_ = false;    // answered, also when the firmware is too old to know the question
    this->last_text_ms_ = this->now_;
    return;
  }
  // The answer to !LV0: the startup line's text without the name, so that it is never taken for a start.
  // Passed on with it, like the startup line.
  if (const char *v = find(s, n, "FPV ")) {
    const char *end = s + n;
    while (end > v && (end[-1] == '\n' || end[-1] == '\r' || end[-1] == ' '))
      end--;
    this->last_text_ms_ = this->now_;
    if (end - v <= 4)
      return;
    snprintf(this->dryer_fw_, sizeof this->dryer_fw_, "%s%.*s", v[4] == 'V' ? OLD_NAME : NAME, (int) (end - v - 4), v + 4);
    if (this->io_.line)
      this->io_.line(this->io_.ctx, (const uint8_t *) this->dryer_fw_, strlen(this->dryer_fw_));
    return;
  }
  if (boot) {
    const char *end = s + n;
    while (end > boot && (end[-1] == '\n' || end[-1] == '\r' || end[-1] == ' '))
      end--;
    int len = end - boot;
    snprintf(this->dryer_fw_, sizeof this->dryer_fw_, "%.*s", len, boot);
  }
  if (mark) {
    bool resumed = status && (!this->status_heard_ || this->now_ - this->last_status_ms_ > START_GAP_MS);
    this->last_text_ms_ = this->now_;
    this->heard_ = true;
    this->next_probe_ms_ = this->now_;
    this->on_firmware_line_();
    this->status_heard_ = true;   // status lines following a boot line are the same start
    this->last_status_ms_ = this->now_;
    if (boot)
      this->on_start_(true);
    else if (resumed)
      this->on_start_(false);
  } else if (find(s, n, "FPR ") || find(s, n, "FPX ")) {
    this->last_text_ms_ = this->now_;
  }
  if (this->io_.line)
    this->io_.line(this->io_.ctx, (const uint8_t *) s, n);
}

// The firmware is talking: an updater is not.
void UpdaterCore::on_firmware_line_() {
  switch (this->phase_) {
    case Phase::FOUND:
      this->pend_.active = false;
      this->set_phase_(Phase::IDLE);
      return;
    case Phase::HELLO:
    case Phase::BEGIN:
    case Phase::DATA:
    case Phase::FINISH:
      this->fail_("The dryer restarted or stopped waiting during the transfer. Its firmware was not changed. "
                  "Try again.");
      return;
    case Phase::INSTALL:   // its answer was lost and the dryer is already back
      this->pend_.active = false;
      this->free_file_();
      this->install_ms_ = this->now_;
      this->answered_ = false;
      this->set_phase_(Phase::WAIT_NEW);
      return;
    case Phase::LEAVING:
      this->pend_.active = false;
      this->set_phase_(this->result_ == Result::NONE ? Phase::IDLE : Phase::FAILED);
      return;
    default:
      return;
  }
}

void UpdaterCore::on_start_(bool boot_line) {
  // a boot line is followed by status lines: count the two as one start
  if (!boot_line && this->lu0_want_ && this->lu0_sends_ == 0)
    return;
  this->lu0_want_ = true;
  this->lu0_sends_ = 0;
  this->lu0_due_ms_ = this->now_ + (boot_line ? 3000 : 500);
  if (this->phase_ == Phase::WAIT_NEW || this->phase_ == Phase::TRIAL) {
    this->boot_ms_ = this->now_;
    this->answered_ = false;
    if (this->phase_ == Phase::WAIT_NEW)
      this->set_phase_(Phase::TRIAL);
  }
}

// The dryer's own word on the trial: 2 on trial, 1 not on trial.
void UpdaterCore::on_trial_answer_(char value) {
  if (value == '2') {
    this->on_trial_ = true;
    this->lu0_want_ = true;   // ask again
    this->lu0_sends_ = 0;
    this->lu0_due_ms_ = this->now_ + TRIAL_ASK_MS;
  } else if (value == '1' && this->on_trial_) {
    this->finish_(Result::OK, "Installed. The new firmware passed its test and the dryer will keep it.", Phase::DONE);
  } else if (value == '1' && this->now_ - this->boot_ms_ < TOO_SOON_MS) {
    this->finish_(Result::FAILED,
                  "The install didn't happen: the dryer is still running its previous firmware, unchanged. Send "
                  "the file again.",
                  Phase::FAILED);
  } else {
    this->finish_(Result::UNSURE,
                  "The dryer is running and answering, but the ESP32 didn't see the test itself. Check that the "
                  "version shown is the one you sent; if not, send the file again.",
                  Phase::DONE);
  }
}

void UpdaterCore::ask_version() {
  this->lv0_want_ = true;
  this->lv0_sends_ = 0;
  this->lv0_due_ms_ = this->now_ + 200;
}

void UpdaterCore::on_reply_(const char *s) {
  // "FPR LU0 OK 1" / "FPR LU1 BUSY 0"
  char which = s[6];
  const char *res = s + 8;
  this->last_text_ms_ = this->now_;
  if (which == '0') {
    this->lu0_want_ = false;
    if (!this->dryer_fw_[0] && !strncmp(res, "OK", 2))
      this->ask_version();
    if (this->phase_ == Phase::TRIAL && !strncmp(res, "OK", 2))
      this->answered_ = true;
    if (this->phase_ == Phase::TRIAL && !strncmp(res, "OK", 2))
      this->on_trial_answer_(res[2] == ' ' ? res[3] : 0);
  } else if (which == '1' && this->phase_ == Phase::ASK && !this->lu1_ok_) {
    if (!strncmp(res, "OK 1", 4)) {
      this->lu1_ok_ = true;
      this->pend_.active = false;
      this->step_ms_ = this->now_;
    } else if (!strncmp(res, "BUSY", 4)) {
      this->fail_("The dryer is busy: a chamber is on or still hot, or someone is in a menu, or it has just "
                  "started. Nothing was changed. Stop both chambers, let them cool, and press Install again.");
    } else if (!strncmp(res, "FAIL", 4)) {
      this->fail_("This dryer has no updater. It has to be installed once with the ST-Link.");
    } else if (!strncmp(res, "CMD", 3)) {
      this->fail_("This dryer's firmware has no update command. Flash it once with the ST-Link.");
    }
  }
}

void UpdaterCore::rx(uint8_t c, uint32_t now) {
  this->now_ = now;
  this->text_byte_(c);
  if (this->binary_ || this->frame_n_)
    this->frame_byte_(c);
}

/* ================= time ================= */
void UpdaterCore::poll(uint32_t now) {
  this->now_ = now;

  if (this->frame_n_ && now - this->frame_ms_ > 50) {   // a message that stopped half way
    this->skip_frame_();
    this->parse_frames_();
  }
  if (this->text_n_ && now - this->text_ms_ >= LINE_IDLE_MS)
    this->end_line_();

  if (this->uploading_ && now - this->upload_ms_ > UPLOAD_STALL_MS)
    this->free_file_();
  if (this->file_.ready && !this->session_() && now - this->upload_ms_ > FILE_KEPT_MS)
    this->free_file_();

  if (this->pend_.active && now - this->pend_.sent_ms >= ANSWER_MS) {
    if (this->pend_.sends < this->pend_.max_sends)
      this->resend_();
    else
      this->on_no_answer_();
  }
  // not in a conversation any more: what comes in is text again
  if (this->binary_ && !this->pend_.active && !this->session_() && this->phase_ != Phase::FOUND &&
      now - this->frame_sent_ms_ > 1500) {
    this->binary_ = false;
    this->frame_n_ = 0;
    this->text_n_ = 0;
  }

  switch (this->phase_) {
    case Phase::IDLE:
    case Phase::DONE:
    case Phase::FAILED: {
      uint32_t quiet = this->heard_ ? SILENT_MS : SILENT_AT_START_MS;
      if (!this->pend_.active && now - this->last_text_ms_ >= quiet && reached(now, this->next_probe_ms_)) {
        this->next_probe_ms_ = now + PROBE_MS;
        this->send_frame_(T_HELLO, nullptr, 0, PROBE_SENDS);
      }
      break;
    }
    case Phase::FOUND:
      if (this->reason_ == 4)
        break;
      if (reached(now, this->hold_end_ms_)) {
        this->pend_.active = false;
        this->leave_quietly_();
      } else if (!this->pend_.active && now - this->step_ms_ >= HELLO_EVERY_MS) {
        this->step_ms_ = now;
        this->send_frame_(T_HELLO, nullptr, 0, 4);
      }
      break;
    case Phase::SETTLE:
      if (now - this->phase_ms_ >= SETTLE_MS) {
        this->set_phase_(Phase::ASK);
        this->lu1_round_ = 1;
        this->lu1_ok_ = false;
        this->probing_ = false;
        this->pend_.active = false;
        this->reason_ = 0;
        this->send_line_(LU1);
      }
      break;
    case Phase::ASK:
      if (this->lu1_ok_) {
        if (now - this->step_ms_ >= AFTER_LU1_MS) {
          this->set_phase_(Phase::HELLO);
          this->probing_ = true;
          this->send_hello_();
        }
      } else if (!this->probing_) {
        if (now - this->step_ms_ >= LU1_REPLY_MS) {   // no reply: is the updater there already?
          this->probing_ = true;
          this->step_ms_ = now;
          this->send_frame_(T_HELLO, nullptr, 0, 1);
        }
      } else if (!this->pend_.active) {               // the probe went unanswered too
        if (++this->lu1_round_ > 3) {
          this->abort_("The dryer didn't answer. Check that it is on and the serial wires are connected.");
        } else {
          this->probing_ = false;
          this->step_ms_ = now;
          this->send_line_(LU1);
        }
      }
      break;
    case Phase::HELLO:
      if (!this->probing_) {
        this->probing_ = true;
        this->send_hello_();
      }
      break;
    case Phase::LEAVING:
      if (this->lu1_ok_ && now - this->step_ms_ >= LEAVE_BACK_MS && !this->pend_.active) {
        this->set_phase_(this->result_ == Result::NONE ? Phase::IDLE : Phase::FAILED);
      }
      break;
    case Phase::WAIT_NEW:
    case Phase::TRIAL: {
      if (now - this->install_ms_ >= NEW_GIVE_UP_MS) {
        if (this->answered_) {
          this->finish_(Result::UNSURE,
                        "The new firmware runs and answers, but the dryer hasn't recorded that it passed its test. "
                        "If the dryer pauses for a minute at a later start, send the file again.",
                        Phase::DONE);
          break;
        }
        this->finish_(Result::FAILED,
                      "Nothing has been heard from the new firmware. Unplug the dryer and plug it in again, up to 3 "
                      "times; after that it waits for another file.",
                      Phase::FAILED);
        break;
      }
      if (this->phase_ == Phase::TRIAL) {
        if (!this->answered_ && now - this->boot_ms_ >= ANSWER_LIMIT_MS) {
          this->finish_(Result::FAILED,
                        "The new firmware runs but doesn't answer the ESP32, so it has not passed its test. Unplug "
                        "and replug the dryer up to 3 times; then it waits for another file.",
                        Phase::FAILED);
          break;
        }
      }
      if (!this->pend_.active && now - this->last_text_ms_ >= NEW_SILENT_MS && reached(now, this->next_probe_ms_)) {
        this->next_probe_ms_ = now + PROBE_MS;
        this->send_frame_(T_HELLO, nullptr, 0, PROBE_SENDS);
      }
      break;
    }
    default:
      break;
  }

  // !LU0 after every start of the dryer, between its lines
  if (this->lu0_want_ && reached(now, this->lu0_due_ms_) && !this->pend_.active && !this->text_n_ &&
      (this->phase_ == Phase::IDLE || this->phase_ == Phase::TRIAL || this->phase_ == Phase::DONE ||
       this->phase_ == Phase::FAILED)) {
    if (this->lu0_sends_ >= (this->phase_ == Phase::TRIAL ? 30 : 3)) {
      this->lu0_want_ = false;
    } else {
      this->lu0_sends_++;
      this->lu0_due_ms_ = now + 2000;
      this->send_line_(LU0);
    }
  }

  // !LV0 the same way, but never during an update
  if (this->lv0_want_ && !this->lu0_want_ && reached(now, this->lv0_due_ms_) && !this->pend_.active && !this->text_n_ &&
      (this->phase_ == Phase::IDLE || this->phase_ == Phase::DONE || this->phase_ == Phase::FAILED)) {
    if (this->lv0_sends_ >= 3) {
      this->lv0_want_ = false;
    } else {
      this->lv0_sends_++;
      this->lv0_due_ms_ = now + 2000;
      this->send_line_(LV0);
    }
  }
}

}  // namespace dryer_update
