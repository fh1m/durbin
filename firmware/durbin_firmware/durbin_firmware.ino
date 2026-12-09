#include "esp_system.h"
#include <Arduino.h>
#include <Adafruit_BNO08x.h>
#include <Wire.h>
#include <driver/mcpwm_cap.h>
#include <driver/mcpwm_sync.h>
#include <esp_task_wdt.h>
#include <esp_timer.h>
#include <freertos/queue.h>
#include <inttypes.h>

constexpr int TriggerPin = 4;
constexpr int LoopbackPin = 7;
constexpr int LeftStrobePin = 1;
constexpr int RightStrobePin = 2;
constexpr int ImuInterruptPin = 44;
constexpr int SdaPin = 6;
constexpr int SclPin = 5;
constexpr int ImuResetPin = 8;
constexpr int ImuSelectPin = 3;
constexpr uint8_t ImuAddress = 0x4b;
constexpr unsigned ImuPeriodUs = 5000;
constexpr unsigned ImuIrqCapacity = 32;
constexpr size_t MaxPulses = 128;
constexpr unsigned FinalPulseSettleUs = 22000;
constexpr unsigned AnchorPeriodUs = 33333;
constexpr unsigned MaxRunPulses = 1000;
constexpr unsigned RunPeriodUs = 8328;
constexpr unsigned ScanBlockPulses = 40;
constexpr unsigned LongScanBlockPulses = 92;
constexpr unsigned StreamLeaseUs = 750000;
// A stream is a looping pulse train in hardware, stopped only by this loop when
// its lease runs out. A hung loop would trigger the cameras forever, so the loop
// is watched: one second without a pass resets the chip, which stops the train.
// No pass is longer than the 10 ms I2C timeout; the 620 ms wait for the inertial
// unit runs in setup(), before the watch starts.
constexpr uint32_t LoopWatchdogMs = 1000;

struct Edge {
  uint32_t ticks;
  uint64_t serviceUs;
  char channel;
  bool high;
};

static QueueHandle_t edges;
static mcpwm_cap_timer_handle_t captureTimer;
static uint32_t captureHz, bootId, messageNumber;
static uint64_t captureOriginUs, runDoneAfterUs;
static volatile uint32_t edgeDrops;
static uint32_t txDrops;
static unsigned imuStage;
static rmt_data_t pulses[MaxPulses];
static rmt_data_t runSymbols[LongScanBlockPulses + 1];
static bool triggerReady, imuReady, shotActive, sampleClockValid;
static bool imuResetPending;
static unsigned streamRequest;
static unsigned streamPeriodUs;
static uint32_t streamTxDrops, streamEdgeDrops;
static const char* streamEndReason = "stop";
static bool streamEndPending;   // kept until sent: a full buffer is often why the stream ended
static uint64_t streamLeaseUntil, streamStopRequestedAt, lastTriggerFallUs;
static bool streamPriming;
// One loop of the stream. Some of its pulses are 1 us longer, so the mean period
// can be set in steps of 1/64 us: the cameras' own frame is not a whole number of
// microseconds, and a trigger that is slightly short of it re-times them (findings.md).
constexpr unsigned StreamLoop = 64;
static rmt_data_t streamPulse[StreamLoop];
// The lock. In the kept-running regime the delay from trigger to exposure drifts
// with the difference between our period and the cameras' frame. Given two
// fractions that bracket that frame, the stream switches between them to hold the
// delay inside a band, so the cameras never re-time themselves.
constexpr int64_t LockLowUs = 1150, LockHighUs = 1400;
static unsigned streamHigh, streamExtra, lockSlow, lockFast;
static bool lockEnabled;
static uint64_t lastTriggerRiseTime;
// MARK: one pulse of the running loop made an anchor period for a single pass, so a camera
// that must lock again (it left the bus, or lost a frame among its first) finds one
// unique gap without the stream stopping. A stopped stream restarts both sensors and
// costs the other camera its frames (findings.md). The loop's phase is known from the
// trigger's own rises: rises 0 and 1 are the anchors, rise n is loop pulse (n - 2) % 64.
constexpr unsigned MarkAheadPulses = 4;
static uint32_t streamRises;
static int markIndex = -1;
static unsigned markGapSent;   // the gap asked for: it is seen when a rise comes past half-way to it
static uint64_t markSentAt;
static int64_t lastDelayUs = -1;
// The looping pattern lives in the pulse generator's own memory, 48 words a block.
// The lock rewrites single words of it in place, so the train never stops: handing
// the generator a new pattern leaves one 36 ms hole and a lost exposure (findings.md).
extern "C" volatile uint32_t RMTMEM;
static volatile uint32_t* lockMemory;

// Find our pattern in the generator's memory; refuse to touch anything that is not it.
bool findStreamMemory() {
  for (unsigned channel = 0; channel + 2 <= 4; ++channel) {
    volatile uint32_t* words = &RMTMEM + channel * 48;
    bool same = true;
    for (unsigned index = 0; same && index < StreamLoop; ++index)
      same = words[index] == streamPulse[index].val;
    if (same) {
      lockMemory = words;
      return true;
    }
  }
  lockMemory = nullptr;
  return false;
}

void buildStreamLoop(unsigned period, unsigned high, unsigned extra) {
  for (unsigned index = 0; index < StreamLoop; ++index) {
    // Spread the longer pulses evenly through the loop.
    const bool longer = (index + 1) * extra / StreamLoop != index * extra / StreamLoop;
    streamPulse[index] = {};
    streamPulse[index].level0 = 1;
    streamPulse[index].duration0 = high;
    streamPulse[index].duration1 = period - high + longer;
  }
  streamExtra = extra;
}
struct ImuIrq {
  uint64_t timeUs;
  uint32_t sequence;
};
static ImuIrq imuIrqs[ImuIrqCapacity], packetIrq;
static unsigned irqRead, irqCount, irqHighWater;
static uint32_t irqDrops, imuReadErrors, imuAuxDrops;
static unsigned siPeriodUs = ImuPeriodUs, rawPeriodUs;
static uint64_t imuReadStartUs, imuReadEndUs;
static volatile uint32_t imuInterruptNumber;
static portMUX_TYPE imuInterruptLock = portMUX_INITIALIZER_UNLOCKED;
static char input[80];
static size_t inputLength;
static bool inputOverflow;

uint16_t crc16(const char* data, size_t size) {
  uint16_t crc = 0xffff;
  for (size_t i = 0; i < size; ++i) {
    crc ^= uint16_t(uint8_t(data[i])) << 8;
    for (int bit = 0; bit < 8; ++bit)
      crc = (crc & 0x8000) ? (crc << 1) ^ 0x1021 : crc << 1;
  }
  return crc;
}

bool emit(const char* kind, const char* fields, bool deferIfFull = false) {
  char line[240];
  int size = snprintf(line, sizeof line, "D1,%" PRIu32 ",%" PRIu32 ",%s,%s",
                      bootId, uint32_t(messageNumber + 1), kind, fields);
  if (size <= 0 || size + 6 >= int(sizeof line)) {
    ++messageNumber;
    ++txDrops;
    return false;
  }
  size += snprintf(line + size, sizeof line - size, ",%04x\n", unsigned(crc16(line, size)));
  if (deferIfFull && Serial.availableForWrite() < size)
    return false;
  ++messageNumber;
  if (Serial.availableForWrite() < size || Serial.write(reinterpret_cast<uint8_t*>(line), size) != size) {
    ++txDrops;
    return false;
  }
  return true;
}

bool IRAM_ATTR onEdge(mcpwm_cap_channel_handle_t, const mcpwm_capture_event_data_t* data, void* context) {
  Edge edge{data->cap_value, uint64_t(esp_timer_get_time()),
            *static_cast<const char*>(context), data->cap_edge == MCPWM_CAP_EDGE_POS};
  BaseType_t wake = pdFALSE;
  if (xQueueSendFromISR(edges, &edge, &wake) != pdTRUE)
    edgeDrops = edgeDrops + 1;
  return wake == pdTRUE;
}

void IRAM_ATTR imuInterrupt() {
  const uint64_t stamp = esp_timer_get_time();
  portENTER_CRITICAL_ISR(&imuInterruptLock);
  imuInterruptNumber = imuInterruptNumber + 1;
  if (irqCount == ImuIrqCapacity) {
    ++irqDrops;
    irqRead = irqCount = 0;
  }
  imuIrqs[(irqRead + irqCount) % ImuIrqCapacity] = {stamp, imuInterruptNumber};
  ++irqCount;
  if (irqCount > irqHighWater)
    irqHighWater = irqCount;
  portEXIT_CRITICAL_ISR(&imuInterruptLock);
}

bool startCaptureClock() {
  edges = xQueueCreate(256, sizeof(Edge));
  if (!edges)
    return false;
  mcpwm_capture_timer_config_t config{};
  config.group_id = 0;
  config.clk_src = MCPWM_CAPTURE_CLK_SRC_DEFAULT;
  if (mcpwm_new_capture_timer(&config, &captureTimer) != ESP_OK ||
      mcpwm_capture_timer_get_resolution(captureTimer, &captureHz) != ESP_OK)
    return false;

  static const int pins[] = {LoopbackPin, LeftStrobePin, RightStrobePin};
  static const char names[] = {'T', 'L', 'R'};
  for (size_t i = 0; i < 3; ++i) {
    mcpwm_capture_channel_config_t channelConfig{};
    channelConfig.gpio_num = pins[i];
    channelConfig.prescale = 1;
    channelConfig.flags.pos_edge = true;
    channelConfig.flags.neg_edge = true;
    mcpwm_cap_channel_handle_t channel;
    mcpwm_capture_event_callbacks_t callbacks{.on_cap = onEdge};
    if (mcpwm_new_capture_channel(captureTimer, &channelConfig, &channel) != ESP_OK ||
        mcpwm_capture_channel_register_event_callbacks(channel, &callbacks, const_cast<char*>(&names[i])) != ESP_OK ||
        mcpwm_capture_channel_enable(channel) != ESP_OK)
      return false;
  }

  mcpwm_sync_handle_t sync;
  mcpwm_soft_sync_config_t sourceConfig{};
  if (mcpwm_new_soft_sync_src(&sourceConfig, &sync) != ESP_OK)
    return false;
  mcpwm_capture_timer_sync_phase_config_t phase{};
  phase.sync_src = sync;
  phase.direction = MCPWM_TIMER_DIRECTION_UP;
  if (mcpwm_capture_timer_set_phase_on_sync(captureTimer, &phase) != ESP_OK ||
      mcpwm_capture_timer_enable(captureTimer) != ESP_OK ||
      mcpwm_capture_timer_start(captureTimer) != ESP_OK)
    return false;
  const uint64_t before = esp_timer_get_time();
  if (mcpwm_soft_sync_activate(sync) != ESP_OK)
    return false;
  captureOriginUs = (before + esp_timer_get_time()) / 2;
  return true;
}

uint64_t edgeTime(const Edge& edge) {
  // Reconstruct the 32-bit capture wrap using the system clock as a coarse reference.
  const int64_t elapsedUs = int64_t(edge.serviceUs) - int64_t(captureOriginUs);
  const int64_t ticksPerUs = captureHz / 1000000;
  const int64_t expectedTicks = elapsedUs * ticksPerUs;
  const int32_t correction = int32_t(edge.ticks - uint32_t(expectedTicks));
  return int64_t(captureOriginUs) + (expectedTicks + correction) / ticksPerUs;
}

int imuOpen(sh2_Hal_t*);
void imuClose(sh2_Hal_t*) {}
uint32_t imuClock(sh2_Hal_t*) { return uint32_t(esp_timer_get_time()); }

int imuWrite(sh2_Hal_t*, uint8_t* data, unsigned size) {
  if (size > 256)
    return 0;
  Wire.beginTransmission(ImuAddress);
  const auto count = Wire.write(data, size);
  return Wire.endTransmission() == 0 && count == size ? size : 0;
}

// The unit is reset by its reset line, not by a command: a unit that is not
// already listening never hears the command (findings.md, Controller). The
// line is pulsed low and then released, because the breakout pulls it up.
int imuOpen(sh2_Hal_t*) {
  pinMode(ImuSelectPin, OUTPUT);
  digitalWrite(ImuSelectPin, HIGH);
  pinMode(ImuResetPin, OUTPUT);
  digitalWrite(ImuResetPin, LOW);
  delay(20);
  pinMode(ImuResetPin, INPUT_PULLUP);
  for (unsigned waited = 0; waited < 600; ++waited) {
    if (!digitalRead(ImuInterruptPin)) {
      imuStage = 2;
      return 0;
    }
    delay(1);
  }
  return -1;
}

bool readImuBytes(uint8_t* target, unsigned size) {
  if (Wire.requestFrom(ImuAddress, size) != size) {
    while (Wire.available())
      Wire.read();
    return false;
  }
  for (unsigned i = 0; i < size; ++i)
    target[i] = Wire.read();
  return true;
}

int imuRead(sh2_Hal_t*, uint8_t* data, unsigned capacity, uint32_t* timestamp) {
  if (digitalRead(ImuInterruptPin) != LOW)
    return 0;
  imuReadStartUs = esp_timer_get_time();
  portENTER_CRITICAL(&imuInterruptLock);
  sampleClockValid = irqCount != 0;
  if (sampleClockValid) {
    // SH-2's I2C transaction responds to the most recent assertion. Edges
    // observed while servicing the previous transaction are not a FIFO of packets.
    irqDrops += irqCount - 1;
    packetIrq = imuIrqs[(irqRead + irqCount - 1) % ImuIrqCapacity];
    irqRead = irqCount = 0;
  }
  portEXIT_CRITICAL(&imuInterruptLock);
  uint8_t header[4];
  if (!readImuBytes(header, sizeof header)) {
    ++imuReadErrors;
    return 0;
  }
  const unsigned size = (unsigned(header[1] & 0x7f) << 8) | header[0];
  if (size < sizeof header || size > capacity || !readImuBytes(data, size)) {
    ++imuReadErrors;
    return 0;
  }
  imuReadEndUs = esp_timer_get_time();
  *timestamp = sampleClockValid ? uint32_t(packetIrq.timeUs) : 0;
  return size;
}

bool imuAux(const char* kind, const char* fields) {
  // Keep auxiliary evidence from consuming the reserve for edge and SI reports.
  if (Serial.availableForWrite() >= 2048 && emit(kind, fields, true))
    return true;
  ++imuAuxDrops;
  return false;
}

void imuEvent(void*, sh2_SensorEvent_t* event) {
  sh2_SensorValue_t value{};
  if (imuResetPending || !sampleClockValid || sh2_decodeSensorEvent(&value, event) != SH2_OK)
    return;
  const uint32_t sampleLow = uint32_t(event->timestamp_uS);
  const uint64_t now = esp_timer_get_time();
  const int64_t age = int32_t(uint32_t(now) - sampleLow);
  if (age < -5000 || age > 100000)
    return;
  const uint64_t sampleUs = int64_t(now) - age;
  // The bundled SH-2 decoder masks off status bits and leaves value.delay unset.
  const unsigned status = event->report[2];
  const uint32_t delayUs = (((status & 0xfc) << 6) + event->report[3]) * 100;
  char fields[200];
  const char* name;
  if (value.sensorId == SH2_ACCELEROMETER) {
    name = "ACCEL";
    const auto& a = value.un.accelerometer;
    snprintf(fields, sizeof fields, "ACCEL,%" PRIu64 ",%u,%u,%.8g,%.8g,%.8g",
             sampleUs, value.sequence, value.status & 3, a.x, a.y, a.z);
  } else if (value.sensorId == SH2_GYROSCOPE_UNCALIBRATED) {
    name = "GYRO";
    const auto& g = value.un.gyroscopeUncal;
    snprintf(fields, sizeof fields, "GYRO,%" PRIu64 ",%u,%u,%.8g,%.8g,%.8g,%.8g,%.8g,%.8g",
             sampleUs, value.sequence, value.status & 3, g.x, g.y, g.z, g.biasX, g.biasY, g.biasZ);
  } else if (value.sensorId == SH2_RAW_ACCELEROMETER || value.sensorId == SH2_RAW_GYROSCOPE) {
    const bool gyro = value.sensorId == SH2_RAW_GYROSCOPE;
    const auto& a = value.un.rawAccelerometer;
    const auto& g = value.un.rawGyroscope;
    const int x = gyro ? g.x : a.x, y = gyro ? g.y : a.y, z = gyro ? g.z : a.z;
    const bool rail = abs(x) >= 32767 || abs(y) >= 32767 || abs(z) >= 32767;
    char temperature[12] = "-";
    if (gyro)
      snprintf(temperature, sizeof temperature, "%d", g.temperature);
    snprintf(fields, sizeof fields, "1,%s,%" PRIu64 ",%" PRIu32 ",%u,%u,%" PRIu32 ",%" PRIu64
             ",%" PRIu32 ",%" PRIu64 ",%" PRIu64 ",%d,%d,%d,%s,%d",
             gyro ? "GYRO" : "ACCEL", sampleUs, gyro ? g.timestamp : a.timestamp, value.sequence, status,
             delayUs, packetIrq.timeUs, packetIrq.sequence, imuReadStartUs, imuReadEndUs, x, y, z,
             temperature, rail);
    imuAux("IMURAW", fields);
    return;
  } else {
    return;
  }
  emit("IMU", fields);
  if (rawPeriodUs) {
    snprintf(fields, sizeof fields, "1,%s,%" PRIu64 ",%u,%u,%" PRIu32 ",%" PRIu64 ",%" PRIu32 ",%" PRIu64
             ",%" PRIu64, name, sampleUs, value.sequence, status, delayUs,
             packetIrq.timeUs, packetIrq.sequence, imuReadStartUs, imuReadEndUs);
    imuAux("IMUT", fields);
  }
}

void imuAsync(void*, sh2_AsyncEvent_t* event) {
  if (event->eventId == SH2_RESET)
    imuResetPending = true;
}

bool configureImuReports() {
  sh2_SensorConfig_t config{};
  config.reportInterval_us = siPeriodUs;
  if (sh2_setSensorConfig(SH2_ACCELEROMETER, &config) != SH2_OK ||
      sh2_setSensorConfig(SH2_GYROSCOPE_UNCALIBRATED, &config) != SH2_OK)
    return false;
  config.reportInterval_us = rawPeriodUs;
  return sh2_setSensorConfig(SH2_RAW_ACCELEROMETER, &config) == SH2_OK &&
         sh2_setSensorConfig(SH2_RAW_GYROSCOPE, &config) == SH2_OK &&
         sh2_setSensorCallback(imuEvent, nullptr) == SH2_OK;
}

bool startImu() {
  pinMode(ImuInterruptPin, INPUT_PULLUP);
  attachInterrupt(ImuInterruptPin, imuInterrupt, FALLING);
  Wire.setBufferSize(512);
  if (!Wire.begin(SdaPin, SclPin, 400000))
    return false;
  Wire.setTimeOut(10);
  imuStage = 1;
  static sh2_Hal_t hal{imuOpen, imuClose, imuRead, imuWrite, imuClock};
  if (sh2_open(&hal, imuAsync, nullptr) != SH2_OK)
    return false;
  imuStage = 3;
  sh2_ProductIds_t ids{};
  if (sh2_getProdIds(&ids) != SH2_OK)
    return false;
  imuStage = 4;
  const bool ok = configureImuReports();
  if (ok)
    imuStage = 5;
  imuResetPending = false;
  return ok;
}

void command() {
  // Bench check of the watchdog: stop feeding it, as a hung loop would.
  if (strcmp(input, "HANG") == 0) {
    emit("ACK", "hang");
    Serial.flush();
    for (;;) {
    }
  }
  if (strcmp(input, "STATUS") == 0) {
    char fields[100];
    // The last field is why this boot happened (esp_reset_reason): a host that
    // sees the boot identifier change reads here whether the controller crashed.
    snprintf(fields, sizeof fields, "%d,%d,%" PRIu32 ",%" PRIu32 ",%" PRIu32 ",%u,%" PRIu32 ",%d,%u,1,1,1,%d",
             triggerReady, imuReady, captureHz, uint32_t(edgeDrops), txDrops, imuStage,
             uint32_t(imuInterruptNumber), digitalRead(ImuInterruptPin), LongScanBlockPulses,
             int(esp_reset_reason()));
    emit("STATUS", fields);
    return;
  }

  unsigned request, count, period, high;
  int parsed = 0;
  if (strcmp(input, "MANIFEST") == 0) {
    char fields[156];
    portENTER_CRITICAL(&imuInterruptLock);
    const unsigned highWater = irqHighWater, missed = irqDrops;
    portEXIT_CRITICAL(&imuInterruptLock);
    snprintf(fields, sizeof fields, "1,1.8.0,RMT+MCPWM+IMURAW+IMUT+WDT+MARK,%u,%u,%u,%u,%u,%u",
             siPeriodUs, rawPeriodUs, highWater, missed, imuReadErrors, imuAuxDrops);
    emit("MANIFEST", fields);
    return;
  }
  if (sscanf(input, "IMUCFG %u %u%n", &period, &count, &parsed) == 2 && input[parsed] == '\0') {
    if (shotActive || !imuReady || period < 5000 || period > 50000 ||
        (count && (count < 10000 || count > 100000))) {
      emit("IMUCFG", "rejected");
      return;
    }
    const unsigned oldSi = siPeriodUs, oldRaw = rawPeriodUs;
    siPeriodUs = period;
    rawPeriodUs = count;
    if (!configureImuReports()) {
      siPeriodUs = oldSi;
      rawPeriodUs = oldRaw;
      imuReady = configureImuReports();
      emit("IMUCFG", "failed");
      return;
    }
    // Measured once in 30 runs: the setting took but all four queries came back empty. Each
    // query's SH-2 code is reported, and the readback is tried again before it says observe.
    sh2_SensorConfig_t accel{}, gyro{}, accelRaw{}, gyroRaw{};
    int codes[4] = {};
    bool verified = false;
    unsigned tries = 0;
    while (!verified && tries < 3) {
      ++tries;
      accel = gyro = accelRaw = gyroRaw = sh2_SensorConfig_t{};
      codes[0] = sh2_getSensorConfig(SH2_ACCELEROMETER, &accel);
      codes[1] = sh2_getSensorConfig(SH2_GYROSCOPE_UNCALIBRATED, &gyro);
      codes[2] = sh2_getSensorConfig(SH2_RAW_ACCELEROMETER, &accelRaw);
      codes[3] = sh2_getSensorConfig(SH2_RAW_GYROSCOPE, &gyroRaw);
      verified = codes[0] == SH2_OK && codes[1] == SH2_OK && codes[2] == SH2_OK && codes[3] == SH2_OK &&
                 accel.reportInterval_us && gyro.reportInterval_us &&
                 ((!count && !accelRaw.reportInterval_us && !gyroRaw.reportInterval_us) ||
                  (count && accelRaw.reportInterval_us && gyroRaw.reportInterval_us));
    }
    char fields[128];
    snprintf(fields, sizeof fields, "%s,%" PRIu32 ",%" PRIu32 ",%" PRIu32 ",%" PRIu32 ",%u,%d,%d,%d,%d",
             verified ? "readback" : "observe", accel.reportInterval_us, gyro.reportInterval_us,
             accelRaw.reportInterval_us, gyroRaw.reportInterval_us, tries, codes[0], codes[1], codes[2],
             codes[3]);
    emit("IMUCFG", fields);
    emit("EVENT", "imu_reset");
    return;
  }
  if (sscanf(input, "KEEP %u%n", &request, &parsed) == 1 && input[parsed] == '\0') {
    if (streamLeaseUntil && streamRequest == request && !streamStopRequestedAt)
      streamLeaseUntil = esp_timer_get_time() + StreamLeaseUs;
    return;
  }
  parsed = 0;
  unsigned markGapUs = AnchorPeriodUs;
  if ((sscanf(input, "MARK %u%n", &request, &parsed) == 1 && input[parsed] == '\0') ||
      (sscanf(input, "MARK %u %u%n", &request, &markGapUs, &(parsed = 0)) == 2 && input[parsed] == '\0')) {
    // The gap's length is the caller's: one bridge restarts its sensor after a 33 ms gap
    // (findings.md), and a lock needs only a gap that differs from the period by over 1 ms.
    if (markGapUs < streamPeriodUs + 1000 || markGapUs > AnchorPeriodUs) {
      emit("ERROR", "mark_gap");
      return;
    }
    if (!streamLeaseUntil || streamRequest != request || streamStopRequestedAt || streamPriming ||
        markIndex >= 0 || streamRises < 2 || (!lockMemory && !findStreamMemory())) {
      emit("ERROR", "mark_unavailable");
      return;
    }
    markIndex = (streamRises - 2 + MarkAheadPulses) % StreamLoop;
    rmt_data_t longer = streamPulse[markIndex];
    longer.duration1 = markGapUs - streamHigh;
    markGapSent = markGapUs;
    lockMemory[markIndex] = longer.val;
    markSentAt = esp_timer_get_time();
    return;
  }
  parsed = 0;
  if (sscanf(input, "STOP %u%n", &request, &parsed) == 1 && input[parsed] == '\0') {
    if (streamLeaseUntil && streamRequest == request && !streamStopRequestedAt)
      streamStopRequestedAt = esp_timer_get_time();
    return;
  }
  parsed = 0;
  unsigned extra = 0;
  lockFast = 0;
  if ((sscanf(input, "STREAM %u %u %u %u %u%n", &request, &period, &high, &extra, &lockFast, &parsed) == 5 ||
       (lockFast = 0, sscanf(input, "STREAM %u %u %u %u%n", &request, &period, &high, &extra, &parsed) == 4) ||
       (extra = 0, sscanf(input, "STREAM %u %u %u%n", &request, &period, &high, &parsed) == 3)) &&
      input[parsed] == '\0') {
    if (extra >= StreamLoop || lockFast >= StreamLoop || !triggerReady || shotActive || !rmtTransmitCompleted(TriggerPin) ||
        period < 8200 || period > 35000 || period - high > 32767 || high < 3000 || high > 5000) {
      emit("ERROR", "stream_unavailable");
      return;
    }
    for (unsigned index = 0; index < 2; ++index) {
      pulses[index] = {};
      pulses[index].level0 = 1;
      pulses[index].duration0 = high;
      pulses[index].duration1 = AnchorPeriodUs-high;
    }
    buildStreamLoop(period, high, extra);
    streamHigh = high;
    lockEnabled = lockFast > extra;
    lockSlow = extra;
    lastDelayUs = -1;
    lockMemory = nullptr;
    if (!rmtWriteAsync(TriggerPin, pulses, 2)) {
      emit("ERROR", "rmt_write");
      return;
    }
    shotActive = streamPriming = true;
    streamRequest = request;
    streamPeriodUs = period;
    streamTxDrops = txDrops;
    streamEdgeDrops = edgeDrops;
    streamEndReason = "stop";
    streamEndPending = false;
    streamStopRequestedAt = 0;
    lastTriggerFallUs = 0;
    lastTriggerRiseTime = 0;
    streamRises = 0;
    markIndex = -1;
    streamLeaseUntil = esp_timer_get_time() + StreamLeaseUs;
    char fields[64];
    snprintf(fields, sizeof fields, "%u,0,%u,%u", request, period, high);
    emit("ACK", fields);
    return;
  }
  parsed = 0;
  if (sscanf(input, "CLOCK %u%n", &request, &parsed) == 1 && input[parsed] == '\0') {
    const uint64_t sample = esp_timer_get_time();
    char fields[64];
    snprintf(fields, sizeof fields, "%u,%" PRIu64, request, sample);
    emit("CLOCK", fields);
    return;
  }
  parsed = 0;
  const bool longScan = strncmp(input, "SCAN2 ", 6) == 0;
  const bool scan = longScan || strncmp(input, "SCAN ", 5) == 0;
  const bool repeated = scan || strncmp(input, "RUN ", 4) == 0;
  const bool anchored = strncmp(input, "TRAIN ", 6) == 0;
  const char* format = longScan ? "SCAN2 %u %u %u %u%n" : scan ? "SCAN %u %u %u %u%n" :
                       repeated ? "RUN %u %u %u %u%n" :
                       anchored ? "TRAIN %u %u %u %u%n" : "PULSE %u %u %u %u%n";
  const unsigned symbols = longScan ? LongScanBlockPulses : scan ? ScanBlockPulses : 1;
  if (sscanf(input, format, &request, &count, &period, &high, &parsed) != 4 ||
      input[parsed] != '\0' || count < (anchored ? 6u : 1u) || count > (repeated ? MaxRunPulses / symbols : MaxPulses) ||
      high < 3000 || high > 5000 || period < 8200 || period > 35000 ||
      high + 1000 > period || period - high > 32767 ||
      (repeated ? (period != RunPeriodUs || count < 2) : uint64_t(count) * period > 1500000)) {
    emit("ERROR", "invalid_command");
    return;
  }

  if (!triggerReady || shotActive || !rmtTransmitCompleted(TriggerPin) || edgeDrops != 0) {
    emit("ERROR", "trigger_unavailable");
    return;
  }
  if (repeated) {
    // A bounded hardware loop emits every period without firmware refills.
    // The final zero symbol ends each loop iteration without extending it.
    for (unsigned index = 0; index < symbols; ++index) {
      const unsigned interval = scan && index < 2 ? AnchorPeriodUs : period;
      runSymbols[index] = {};
      runSymbols[index].level0 = 1;
      runSymbols[index].duration0 = high;
      runSymbols[index].duration1 = interval - high;
    }
    runSymbols[symbols] = {};
    if (!rmtWriteRepeated(TriggerPin, runSymbols, symbols + 1, count)) {
      emit("ERROR", "rmt_write");
      return;
    }
    // The Arduino wrapper reports looping transfers as complete immediately.
    // Hold the active guard through the absolute hardware run duration.
    const unsigned loopDuration = symbols * period + (scan ? 2 * (AnchorPeriodUs - period) : 0);
    runDoneAfterUs = esp_timer_get_time() + uint64_t(count) * loopDuration + FinalPulseSettleUs;
    shotActive = true;
    char fields[100];
    snprintf(fields, sizeof fields, "%u,%u,%u,%u", request, count, period, high);
    emit("ACK", fields);
    return;
  }

  for (unsigned i = 0; i < count; ++i) {
    // Two separated pulses on each side let the host identify the fast
    // section from the frame sequence even when USB timestamps run late.
    const unsigned interval = anchored && (i < 2 || i >= count - 3) ? AnchorPeriodUs : period;
    pulses[i].level0 = 1;
    pulses[i].duration0 = high;
    pulses[i].level1 = 0;
    pulses[i].duration1 = interval - high;
  }
  // Preserve every pulse width and rising-to-rising interval. After the last
  // rise, keep a margin beyond the host's 8 ms strobe delay and 10 ms exposure
  // limits. RMT holds the pin low at completion and the host still drains USB.
  if (anchored || period > FinalPulseSettleUs)
    pulses[count - 1].duration1 = FinalPulseSettleUs - high;
  char fields[100];
  snprintf(fields, sizeof fields, "%u,%u,%u,%u", request, count, period, high);
  if (!rmtWriteAsync(TriggerPin, pulses, count)) {
    emit("ERROR", "rmt_write");
    return;
  }
  shotActive = true;
  emit("ACK", fields);
}

void setup() {
  pinMode(TriggerPin, OUTPUT);
  digitalWrite(TriggerPin, LOW);
  Serial.setTxBufferSize(8192);
  Serial.setTxTimeoutMs(0);
  Serial.begin(115200);
  bootId = esp_random();
  triggerReady = startCaptureClock() && rmtInit(TriggerPin, RMT_TX_MODE, RMT_MEM_NUM_BLOCKS_2, 1000000) &&
                 rmtSetEOT(TriggerPin, 0);
  imuReady = startImu();
  const esp_task_wdt_config_t watch{LoopWatchdogMs, 0, true};
  if (esp_task_wdt_reconfigure(&watch) != ESP_OK)
    esp_task_wdt_init(&watch);
  enableLoopWDT();
}

void loop() {
  for (unsigned budget = 0; Serial.available() && budget < 64; ++budget) {
    const char byte = Serial.read();
    if (byte == '\n') {
      if (!inputOverflow) {
        input[inputLength] = '\0';
        command();
      }
      inputLength = 0;
      inputOverflow = false;
    } else if (byte != '\r') {
      if (inputLength < sizeof input - 1)
        input[inputLength++] = byte;
      else
        inputOverflow = true;
    }
  }

  Edge edge;
  for (unsigned budget = 0; edges && budget < 24 && xQueueReceive(edges, &edge, 0) == pdTRUE; ++budget) {
    if (edge.channel == 'T' && !edge.high)
      lastTriggerFallUs = edge.serviceUs;
    if (edge.channel == 'T' && edge.high) {
      const uint64_t rise = edgeTime(edge);
      if (markIndex >= 0 && lastTriggerRiseTime && rise - lastTriggerRiseTime > (markGapSent + streamPeriodUs) / 2) {
        lockMemory[markIndex] = streamPulse[markIndex].val;
        markIndex = -1;
        char fields[48];
        snprintf(fields, sizeof fields, "mark,%u,%" PRIu64, streamRequest, rise);
        emit("EVENT", fields);
      }
      lastTriggerRiseTime = rise;
      ++streamRises;
    }
    else if (edge.channel == 'L' && !edge.high && lastTriggerRiseTime &&
             edgeTime(edge) - lastTriggerRiseTime < streamPeriodUs)
      lastDelayUs = edgeTime(edge) - lastTriggerRiseTime;
    char fields[80];
    snprintf(fields, sizeof fields, "%c,%d,%" PRIu64 ",%" PRIu32,
             edge.channel, edge.high, edgeTime(edge), edge.ticks);
    emit("EDGE", fields);
  }
  const uint64_t now = esp_timer_get_time();
  if (streamLeaseUntil) {
    // A stream ends by itself when its lease runs out or its evidence breaks
    // (an edge or a line lost during it); it says which, so the host can ask
    // again at once instead of waiting out a silence.
    if (!streamStopRequestedAt) {
      streamEndReason = now >= streamLeaseUntil ? "lease" : edgeDrops != streamEdgeDrops ? "edge_drop"
                      : txDrops != streamTxDrops ? "tx_drop" : nullptr;
      if (streamEndReason)
        streamStopRequestedAt = now;
      else
        streamEndReason = "stop";
    }
    if (streamPriming && rmtTransmitCompleted(TriggerPin)) {
      streamPriming = false;
      if (streamStopRequestedAt || !rmtWriteLooping(TriggerPin, streamPulse, StreamLoop)) {
        if (!streamStopRequestedAt)
          emit("ERROR", "rmt_write");
        streamLeaseUntil = 0;
        runDoneAfterUs = now + FinalPulseSettleUs;
      }
    } else if (!streamPriming && !streamStopRequestedAt && markIndex >= 0 &&
               esp_timer_get_time() - markSentAt > 2ULL * StreamLoop * streamPeriodUs) {
      // The marked pulse should have passed within one loop; restore it rather than leave it.
      lockMemory[markIndex] = streamPulse[markIndex].val;
      markIndex = -1;
      emit("ERROR", "mark_lost");
    } else if (!streamPriming && !streamStopRequestedAt && markIndex < 0 && lockEnabled && lastDelayUs >= 0) {
      // A longer period lets the delay fall; a shorter one lets it climb.
      const unsigned wanted = lastDelayUs > LockHighUs ? lockFast : lastDelayUs < LockLowUs ? lockSlow : streamExtra;
      if (wanted != streamExtra) {
        if (!lockMemory && !findStreamMemory()) {
          lockEnabled = false;
          emit("ERROR", "lock_memory");
        } else {
          buildStreamLoop(streamPeriodUs, streamHigh, wanted);
          for (unsigned index = 0; index < StreamLoop; ++index)
            if (lockMemory[index] != streamPulse[index].val)
              lockMemory[index] = streamPulse[index].val;
          char fields[32];
          snprintf(fields, sizeof fields, "lock,%u,%lld", wanted, (long long)lastDelayUs);
          emit("EVENT", fields);
        }
      }
    } else if (!streamPriming && streamStopRequestedAt &&
               ((lastTriggerFallUs && now-lastTriggerFallUs < 2000 && !digitalRead(LoopbackPin)) ||
                now-streamStopRequestedAt > 2*streamPeriodUs)) {
      if (!rmtWriteLooping(TriggerPin, nullptr, 0))
        emit("ERROR", "rmt_stop");
      streamLeaseUntil = 0;
      runDoneAfterUs = now + FinalPulseSettleUs;
    }
    if (!streamLeaseUntil)
      streamEndPending = true;
  }
  if (streamEndPending) {
    char fields[48];
    snprintf(fields, sizeof fields, "stream_end,%u,%s", streamRequest, streamEndReason);
    if (emit("EVENT", fields, true))
      streamEndPending = false;
  }
  // Keep a completed shot active until its marker can follow all queued edges.
  if (shotActive && !streamLeaseUntil && (runDoneAfterUs ? now >= runDoneAfterUs : rmtTransmitCompleted(TriggerPin)) &&
      uxQueueMessagesWaiting(edges) == 0 && emit("DONE", "pulse_train", true)) {
    shotActive = false;
    runDoneAfterUs = 0;
  }
  if (imuReady) {
    for (unsigned budget = 0; budget < 4 && !imuResetPending && digitalRead(ImuInterruptPin) == LOW; ++budget)
      sh2_service();
    if (imuResetPending && emit("EVENT", "imu_reset", true)) {
      imuResetPending = false;
      imuReady = configureImuReports();
    }
  }
  delay(1);
}
