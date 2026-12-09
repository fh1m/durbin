// Which bus is the BNO08x strapped for, and does it wake after a hardware reset?
//
// The unit picks its bus from PS1 and PS0 at reset: 00 I2C, 01 UART-RVC,
// 10 UART, 11 SPI. PS1 is fixed by the wiring; PS0 is ours. Each round holds
// PS0 in one of four ways, resets the unit, and tries both buses. A unit that
// woke pulls its interrupt line low and its first packet is the SHTP
// advertisement: channel 0, a few hundred bytes.
//
// Reset is pulsed low and then released, never driven high: the breakout
// pulls it up, and the first version of this probe, which drove it, never
// saw the unit wake.
#include <stdio.h>
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/spi_master.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define PIN_SCK 5
#define PIN_MISO 6
#define PIN_MOSI 43
#define PIN_CS 3
#define PIN_INT 44
#define PIN_RST 8
#define PIN_PS0 9

static void drive(int pin, int level) {
  gpio_reset_pin(pin);
  gpio_set_direction(pin, GPIO_MODE_OUTPUT);
  gpio_set_level(pin, level);
}

static void release(int pin, gpio_pull_mode_t pull) {
  gpio_reset_pin(pin);
  gpio_set_direction(pin, GPIO_MODE_INPUT);
  gpio_set_pull_mode(pin, pull);
}

static const char *const STRAPS[] = {"PS0 driven low", "PS0 driven high", "PS0 floating", "PS0 weak pull-down"};

static void strap(int how) {
  if (how == 0)
    drive(PIN_PS0, 0);
  else if (how == 1)
    drive(PIN_PS0, 1);
  else
    release(PIN_PS0, how == 2 ? GPIO_FLOATING : GPIO_PULLDOWN_ONLY);
}

// Reset and return the milliseconds until the interrupt line fell, or -1.
static int reset_unit(void) {
  release(PIN_SCK, GPIO_FLOATING);
  release(PIN_MISO, GPIO_FLOATING);
  release(PIN_MOSI, GPIO_FLOATING);
  drive(PIN_CS, 1);
  drive(PIN_RST, 0);
  vTaskDelay(pdMS_TO_TICKS(20));
  int64_t released = esp_timer_get_time();
  release(PIN_RST, GPIO_PULLUP_ONLY);
  while (esp_timer_get_time() - released < 600000) {
    if (!gpio_get_level(PIN_INT))
      return (int)((esp_timer_get_time() - released) / 1000);
    vTaskDelay(1);
  }
  return -1;
}

static int advertisement(const char *bus, const uint8_t *h) {
  int length = ((h[1] & 0x7f) << 8) | h[0];
  int woke = h[2] == 0 && length >= 20 && length <= 600;
  printf("PROBE   %s header %02x %02x %02x %02x: length %d channel %d -> %s\n", bus, h[0], h[1], h[2], h[3],
         length, h[2], woke ? "ADVERTISEMENT" : "not a packet");
  return woke;
}

static int try_i2c(void) {
  int woke = 0;
  i2c_master_bus_config_t bus_config = {.i2c_port = 0, .sda_io_num = PIN_MISO, .scl_io_num = PIN_SCK,
                                        .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7,
                                        .flags.enable_internal_pullup = true};
  i2c_master_bus_handle_t bus;
  if (i2c_new_master_bus(&bus_config, &bus) != ESP_OK)
    return 0;
  for (int address = 0x4a; address <= 0x4b; ++address) {
    if (i2c_master_probe(bus, address, 50) != ESP_OK)
      continue;
    printf("PROBE   i2c address 0x%02x answers\n", address);
    i2c_device_config_t device_config = {.dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = address,
                                         .scl_speed_hz = 400000, .scl_wait_us = 20000};
    i2c_master_dev_handle_t device;
    uint8_t header[4] = {0};
    if (i2c_master_bus_add_device(bus, &device_config, &device) == ESP_OK) {
      if (i2c_master_receive(device, header, sizeof header, 100) == ESP_OK)
        woke |= advertisement("i2c", header);
      i2c_master_bus_rm_device(device);
    }
  }
  i2c_del_master_bus(bus);
  return woke;
}

static int try_spi(void) {
  int woke = 0;
  spi_bus_config_t bus_config = {.mosi_io_num = PIN_MOSI, .miso_io_num = PIN_MISO, .sclk_io_num = PIN_SCK,
                                 .quadwp_io_num = -1, .quadhd_io_num = -1, .max_transfer_sz = 64};
  spi_device_interface_config_t device_config = {.clock_speed_hz = 1000000, .mode = 3, .spics_io_num = -1,
                                                 .queue_size = 1};
  spi_device_handle_t device;
  if (spi_bus_initialize(SPI2_HOST, &bus_config, SPI_DMA_DISABLED) != ESP_OK)
    return 0;
  if (spi_bus_add_device(SPI2_HOST, &device_config, &device) == ESP_OK) {
    uint8_t tx[4] = {0}, header[4] = {0};
    spi_transaction_t t = {.length = 32, .tx_buffer = tx, .rx_buffer = header};
    vTaskDelay(pdMS_TO_TICKS(2));
    gpio_set_level(PIN_CS, 0);
    spi_device_polling_transmit(device, &t);
    gpio_set_level(PIN_CS, 1);
    woke = advertisement("spi", header);
    spi_bus_remove_device(device);
  }
  spi_bus_free(SPI2_HOST);
  return woke;
}

void app_main(void) {
  release(PIN_INT, GPIO_PULLUP_ONLY);
  for (int round = 1;; ++round) {
    printf("PROBE round %d\n", round);
    for (int how = 0; how < 4; ++how) {
      strap(how);
      int ms = reset_unit();
      printf("PROBE %s: interrupt after %d ms, PS0 reads %d\n", STRAPS[how], ms, gpio_get_level(PIN_PS0));
      int i2c = try_i2c();
      strap(how);
      reset_unit();
      int spi = try_spi();
      printf("PROBE %s: RESULT i2c %s, spi %s\n", STRAPS[how], i2c ? "WORKS" : "no", spi ? "WORKS" : "no");
    }
    vTaskDelay(pdMS_TO_TICKS(1500));
  }
}
