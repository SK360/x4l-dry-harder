// X4L: Dry Harder - MIT license (see LICENSE)
//
// The ESP32's side of wireless dryer updates: the whole protocol as a non-blocking state machine.
// Plain C++17, no ESPHome. Formats and rules: docs/update-format.md.
//
// The caller supplies the clock (milliseconds), hands over every received byte with rx(), calls
// poll() often, and gets bytes to send through Io::tx and the dryer's text lines through Io::line.
// Only rx() and poll() ever call Io::tx or Io::line. Not thread safe: lock around it.
#pragma once
#include <cstddef>
#include <cstdint>

namespace dryer_update {

constexpr size_t HEADER_LEN = 64;
constexpr size_t MAX_FIRMWARE = 47104;
constexpr size_t MAX_FILE = HEADER_LEN + MAX_FIRMWARE;

uint32_t fw_crc(const uint8_t *data, size_t len, uint32_t crc = 0xFFFFFFFFu);

struct Io {
  void *ctx;
  void (*tx)(void *ctx, const uint8_t *data, size_t len);    // to the dryer
  void (*line)(void *ctx, const uint8_t *data, size_t len);  // a line of text from the dryer
  void *(*alloc)(void *ctx, size_t len);                     // may return nullptr
  void (*release)(void *ctx, void *p);
};

enum class Phase : uint8_t {
  IDLE,
  FOUND,      // the dryer's updater is waiting by itself
  SETTLE,     // Install pressed: commands stopped, letting one in flight finish
  ASK,        // !LU1 sent
  HELLO,
  BEGIN,
  DATA,
  FINISH,
  INSTALL,
  LEAVING,    // giving up: telling the updater to start the current firmware
  WAIT_NEW,   // INSTALL sent; waiting for the dryer to come back
  TRIAL,      // the new firmware is running on trial
  DONE,
  FAILED,
};

enum class Result : uint8_t { NONE, OK, FAILED, UNSURE };

struct FileInfo {
  bool ready = false;      // checked and waiting for Install
  uint32_t len = 0, crc = 0, page0 = 0;
  uint8_t board[12] = {0};
  char version[24] = {0};
  uint8_t relearn = 0;     // bit 0 left, bit 1 right
};

class UpdaterCore {
 public:
  explicit UpdaterCore(const Io &io) : io_(io) {}
  ~UpdaterCore() { this->free_file_(); }
  UpdaterCore(const UpdaterCore &) = delete;

  void start(uint32_t now);
  void poll(uint32_t now);
  void rx(uint8_t byte, uint32_t now);

  // The upload. Each returns nullptr, or a message for the user.
  const char *upload_begin(size_t total, uint32_t now);
  void upload_data(size_t index, const uint8_t *data, size_t len, uint32_t now);
  const char *upload_end(uint32_t now);

  // The user's presses. Neither sends anything itself; poll() does.
  const char *install(uint32_t fw_crc_of_file, uint32_t now);
  const char *cancel(uint32_t now);

  // What to show.
  Phase phase() const { return this->phase_; }
  static const char *phase_name(Phase p);
  const char *phase_text() const;       // plain words for the current phase
  const char *message() const { return this->message_; }  // the last result, "" if none
  Result result() const { return this->result_; }
  int progress() const;                 // 0-100
  const FileInfo &file() const { return this->file_; }
  const char *dryer_version() const { return this->dryer_fw_; }  // "" until seen
  int waiting_reason() const;           // the updater's reason while FOUND, else 0
  bool can_install() const;
  bool can_cancel() const;
  bool can_upload() const;
  // The one switch: while true, nothing else may send to the dryer.
  bool commands_paused() const;
  void ask_version();       // the answer arrives as the dryer's version line

 private:
  enum : uint8_t { T_HELLO = 1, T_BEGIN, T_DATA, T_FINISH, T_INSTALL, T_LEAVE, T_INFO = 0x81, T_ACK, T_NAK };

  Io io_;
  Phase phase_ = Phase::IDLE;
  Result result_ = Result::NONE;
  char message_[240] = {0};
  uint32_t now_ = 0;

  // the file
  uint8_t *buf_ = nullptr;
  size_t buf_total_ = 0, buf_got_ = 0;
  bool uploading_ = false, upload_gap_ = false;
  uint32_t upload_ms_ = 0;
  FileInfo file_;
  bool approved_ = false;   // the user pressed Install for the file with approved_crc_
  uint32_t approved_crc_ = 0;

  // what the updater has told us
  bool know_board_ = false;
  uint8_t board_[12] = {0};
  uint32_t page0_ = 0;
  uint8_t reason_ = 0;

  // one message waiting for its answer
  struct Pending {
    bool active = false;
    uint8_t type = 0, num = 0;
    uint8_t sends = 0, max_sends = 0;
    uint16_t len = 0;
    uint32_t sent_ms = 0;
  } pend_;
  uint8_t out_[6 + 260 + 4];
  uint8_t num_ = 0;

  // receiving
  uint8_t frame_[6 + 260 + 4];
  size_t frame_n_ = 0;
  uint32_t frame_ms_ = 0;
  char text_[161];
  size_t text_n_ = 0;
  uint32_t text_ms_ = 0;
  bool binary_ = false;     // a frame was sent and no firmware text has been seen since
  uint32_t frame_sent_ms_ = 0;

  // the dryer's firmware, as heard
  char dryer_fw_[64] = {0};
  uint32_t last_text_ms_ = 0, last_status_ms_ = 0;
  bool heard_ = false, status_heard_ = false;
  uint32_t next_probe_ms_ = 0;

  // asking whether an updater is there: after every start of the dryer
  bool lu0_want_ = false;
  uint8_t lu0_sends_ = 0;
  uint32_t lu0_due_ms_ = 0;

  // asking which firmware the dryer runs: when its startup line was missed, or by ask_version()
  bool lv0_want_ = false;
  uint8_t lv0_sends_ = 0;
  uint32_t lv0_due_ms_ = 0;

  // timers of the current phase
  uint32_t phase_ms_ = 0, step_ms_ = 0;
  uint8_t lu1_round_ = 0;
  bool lu1_ok_ = false, probing_ = false;

  // the transfer
  uint32_t offset_ = 0;
  uint8_t rewinds_ = 0, restarts_begin_ = 0, flash_retries_ = 0, install_retries_ = 0;

  // waiting by itself
  uint32_t found_ms_ = 0, hold_end_ms_ = 0;

  // after INSTALL
  bool answered_ = false;     // !LU0, since the last start
  bool on_trial_ = false;     // the dryer has said, since INSTALL, that its firmware is on trial
  uint32_t boot_ms_ = 0, install_ms_ = 0;

  bool session_() const;    // from Install until the dryer is back
  void set_phase_(Phase p);
  void set_message_(Result r, const char *msg);
  void free_file_();
  void send_frame_(uint8_t type, const uint8_t *payload, size_t len, uint8_t max_sends);
  void resend_();
  void send_line_(const char *line);
  void frame_byte_(uint8_t b);
  void parse_frames_();
  void skip_frame_();
  void on_frame_(uint8_t type, uint8_t num, const uint8_t *p, size_t len);
  void on_answer_(uint8_t type, const uint8_t *p, size_t len);
  void on_no_answer_();
  void take_info_(const uint8_t *p);
  void text_byte_(uint8_t b);
  void end_line_();
  void on_text_(const char *s, size_t n);
  void on_start_(bool boot_line);
  void on_firmware_line_();
  void on_reply_(const char *s);
  void on_trial_answer_(char value);
  void begin_session_();
  void send_hello_();
  void send_begin_();
  void send_data_();
  void send_install_();
  void send_leave_();
  void abort_(const char *why);
  void fail_(const char *why);
  void finish_(Result r, const char *msg, Phase p);
  void found_(uint8_t reason);
  void leave_quietly_();
};

}  // namespace dryer_update
