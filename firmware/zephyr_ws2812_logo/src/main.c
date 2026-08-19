/*
 * SPDX-License-Identifier: Apache-2.0
 */

#include <stdint.h>
#include <stddef.h>
#include <string.h>

#include <zephyr/device.h>
#include <zephyr/drivers/led_strip.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/util.h>

#include <pico/bootrom.h>

#include "generated_frames.h"

LOG_MODULE_REGISTER(pixel_flow_logo, LOG_LEVEL_INF);

#define STRIP_NODE DT_ALIAS(led_strip)
#if !DT_NODE_HAS_STATUS(STRIP_NODE, okay)
#error "No led-strip alias configured"
#endif

#define MATRIX_NODE DT_CHOSEN(pixel_flow_matrix)
#if !DT_NODE_EXISTS(MATRIX_NODE)
#error "No pixel-flow,matrix chosen node configured"
#endif

#define MATRIX_WIDTH DT_PROP(MATRIX_NODE, width)
#define MATRIX_HEIGHT DT_PROP(MATRIX_NODE, height)
#define MATRIX_PIXELS (MATRIX_WIDTH * MATRIX_HEIGHT)
#define MATRIX_BRIGHTNESS_PERCENT DT_PROP(MATRIX_NODE, brightness_percent)
#define MATRIX_START_CORNER DT_PROP(MATRIX_NODE, start_corner)
#define TILE_WIDTH DT_PROP(MATRIX_NODE, tile_width)
#define TILE_HEIGHT DT_PROP(MATRIX_NODE, tile_height)
#define TILE_COLUMNS DT_PROP(MATRIX_NODE, tile_columns)
#define TILE_ROWS DT_PROP(MATRIX_NODE, tile_rows)
#define TILE_SERPENTINE DT_PROP(MATRIX_NODE, tile_serpentine)
#define TILE_CHAIN_SERPENTINE DT_PROP(MATRIX_NODE, tile_chain_serpentine)
#define TILE_PIXELS (TILE_WIDTH * TILE_HEIGHT)
#define STARTUP_TEST_MS DT_PROP(MATRIX_NODE, startup_test_ms)
#define SPIN_MS DT_PROP(MATRIX_NODE, spin_ms)
#define HOLD_MS DT_PROP(MATRIX_NODE, hold_ms)
#define TARGET_FRAME_MS DT_PROP(MATRIX_NODE, target_frame_ms)
#define TOTAL_ROTATIONS DT_PROP(MATRIX_NODE, total_rotations)

#if DT_NODE_HAS_STATUS(DT_NODELABEL(cdc_acm_uart0), okay)
#define USB_CDC_NODE DT_NODELABEL(cdc_acm_uart0)
#define USB_STREAM_ENABLED 1
#else
#define USB_STREAM_ENABLED 0
#endif

#if DT_NODE_HAS_PROP(STRIP_NODE, chain_length)
#define STRIP_NUM_PIXELS DT_PROP(STRIP_NODE, chain_length)
#else
#error "Unable to determine LED strip chain length"
#endif

#define EMBEDDED_LOGO_ENABLED \
	(PIXEL_FLOW_MEDIA_FRAME_COUNT == 0 && MATRIX_WIDTH == 32 && MATRIX_HEIGHT == 32)

BUILD_ASSERT(STRIP_NUM_PIXELS == MATRIX_PIXELS,
	     "LED strip chain-length must match matrix width * height");
BUILD_ASSERT(TILE_WIDTH * TILE_COLUMNS == MATRIX_WIDTH,
	     "tile-width * tile-columns must equal matrix width");
BUILD_ASSERT(TILE_HEIGHT * TILE_ROWS == MATRIX_HEIGHT,
	     "tile-height * tile-rows must equal matrix height");
BUILD_ASSERT(MATRIX_BRIGHTNESS_PERCENT <= 100,
	     "brightness-percent must be between 0 and 100");
BUILD_ASSERT(MATRIX_START_CORNER <= 3,
	     "start-corner must be 0, 1, 2, or 3");
#if PIXEL_FLOW_MEDIA_FRAME_COUNT > 0
BUILD_ASSERT(PIXEL_FLOW_MEDIA_WIDTH == MATRIX_WIDTH,
	     "generated media width must match matrix width");
BUILD_ASSERT(PIXEL_FLOW_MEDIA_HEIGHT == MATRIX_HEIGHT,
	     "generated media height must match matrix height");
#endif

#if EMBEDDED_LOGO_ENABLED
#define LOGO_R 120
#define LOGO_G 210
#define LOGO_B 10

static const uint32_t logo_mask[MATRIX_HEIGHT] = {
	0x00000000, 0x00000000, 0x00000000, 0x00000000,
	0x00000000, 0x00E00700, 0x01F00F80, 0x03F00FC0,
	0x0FF81FF0, 0x0FFC3FF0, 0x07FE7FE0, 0x03FFFFC0,
	0x01FFFF80, 0x007FFE00, 0x003E7C00, 0x001C3800,
	0x00181800, 0x003E7C00, 0x007FFE00, 0x00FFFF00,
	0x03FFFFC0, 0x07FE7FE0, 0x0FFC3FF0, 0x0FF81FF0,
	0x07F00FE0, 0x03F00FC0, 0x01E00780, 0x00000000,
	0x00000000, 0x00000000, 0x00000000, 0x00000000,
};

static const int16_t sin_q15[256] = {
	     0,    804,   1608,   2410,   3212,   4011,   4808,   5602,
	  6393,   7179,   7962,   8739,   9512,  10278,  11039,  11793,
	 12539,  13279,  14010,  14732,  15446,  16151,  16846,  17530,
	 18204,  18868,  19519,  20159,  20787,  21403,  22005,  22594,
	 23170,  23731,  24279,  24811,  25329,  25832,  26319,  26790,
	 27245,  27683,  28105,  28510,  28898,  29268,  29621,  29956,
	 30273,  30571,  30852,  31113,  31356,  31580,  31785,  31971,
	 32137,  32285,  32412,  32521,  32609,  32678,  32728,  32757,
	 32767,  32757,  32728,  32678,  32609,  32521,  32412,  32285,
	 32137,  31971,  31785,  31580,  31356,  31113,  30852,  30571,
	 30273,  29956,  29621,  29268,  28898,  28510,  28105,  27683,
	 27245,  26790,  26319,  25832,  25329,  24811,  24279,  23731,
	 23170,  22594,  22005,  21403,  20787,  20159,  19519,  18868,
	 18204,  17530,  16846,  16151,  15446,  14732,  14010,  13279,
	 12539,  11793,  11039,  10278,   9512,   8739,   7962,   7179,
	  6393,   5602,   4808,   4011,   3212,   2410,   1608,    804,
	     0,   -804,  -1608,  -2410,  -3212,  -4011,  -4808,  -5602,
	 -6393,  -7179,  -7962,  -8739,  -9512, -10278, -11039, -11793,
	-12539, -13279, -14010, -14732, -15446, -16151, -16846, -17530,
	-18204, -18868, -19519, -20159, -20787, -21403, -22005, -22594,
	-23170, -23731, -24279, -24811, -25329, -25832, -26319, -26790,
	-27245, -27683, -28105, -28510, -28898, -29268, -29621, -29956,
	-30273, -30571, -30852, -31113, -31356, -31580, -31785, -31971,
	-32137, -32285, -32412, -32521, -32609, -32678, -32728, -32757,
	-32767, -32757, -32728, -32678, -32609, -32521, -32412, -32285,
	-32137, -31971, -31785, -31580, -31356, -31113, -30852, -30571,
	-30273, -29956, -29621, -29268, -28898, -28510, -28105, -27683,
	-27245, -26790, -26319, -25832, -25329, -24811, -24279, -23731,
	-23170, -22594, -22005, -21403, -20787, -20159, -19519, -18868,
	-18204, -17530, -16846, -16151, -15446, -14732, -14010, -13279,
	-12539, -11793, -11039, -10278,  -9512,  -8739,  -7962,  -7179,
	 -6393,  -5602,  -4808,  -4011,  -3212,  -2410,  -1608,   -804,
};
#endif

static struct led_rgb pixels[STRIP_NUM_PIXELS];
static const struct device *const strip = DEVICE_DT_GET(STRIP_NODE);

#if USB_STREAM_ENABLED
static const struct device *const usb_cdc = DEVICE_DT_GET(USB_CDC_NODE);
#endif

static uint16_t matrix_index(uint8_t x, uint8_t y)
{
	uint8_t px = x;
	uint8_t py = y;

	if (MATRIX_START_CORNER == 2 || MATRIX_START_CORNER == 3) {
		py = MATRIX_HEIGHT - 1U - py;
	}

	if (MATRIX_START_CORNER == 1 || MATRIX_START_CORNER == 3) {
		px = MATRIX_WIDTH - 1U - px;
	}

	const uint8_t tile_x = px / TILE_WIDTH;
	const uint8_t tile_y = py / TILE_HEIGHT;
	const uint8_t local_y = py % TILE_HEIGHT;
	uint8_t local_x = px % TILE_WIDTH;
	uint8_t ordered_tile_x = tile_x;

	if (TILE_CHAIN_SERPENTINE && (tile_y & 1U) != 0U) {
		ordered_tile_x = TILE_COLUMNS - 1U - ordered_tile_x;
	}

	if (TILE_SERPENTINE && (local_y & 1U) != 0U) {
		local_x = TILE_WIDTH - 1U - local_x;
	}

	const uint16_t tile_index =
		((uint16_t)tile_y * TILE_COLUMNS) + ordered_tile_x;
	const uint16_t local_index =
		((uint16_t)local_y * TILE_WIDTH) + local_x;

	return (tile_index * TILE_PIXELS) + local_index;
}

static struct led_rgb scale_rgb_percent(uint8_t r, uint8_t g, uint8_t b,
					uint8_t brightness_percent)
{
	return (struct led_rgb) {
		.r = (r * brightness_percent) / 100,
		.g = (g * brightness_percent) / 100,
		.b = (b * brightness_percent) / 100,
	};
}

#if EMBEDDED_LOGO_ENABLED
static bool logo_pixel_on(uint8_t x, uint8_t y)
{
	return (logo_mask[y] & BIT(x)) != 0U;
}

static int32_t q15_round_shift(int32_t value)
{
	if (value >= 0) {
		return (value + BIT(14)) >> 15;
	}

	return -(((-value) + BIT(14)) >> 15);
}

static int32_t div2_round(int32_t value)
{
	if (value >= 0) {
		return (value + 1) / 2;
	}

	return (value - 1) / 2;
}

static uint8_t angle_index_for_elapsed(uint32_t elapsed_ms)
{
	uint64_t elapsed = elapsed_ms;
	uint64_t spin = SPIN_MS;
	uint64_t angle = elapsed * elapsed * TOTAL_ROTATIONS * 256U;

	angle /= spin * spin;
	return (uint8_t)angle;
}

static void render_logo(uint8_t angle_index)
{
	const int16_t sinv = sin_q15[angle_index];
	const int16_t cosv = sin_q15[(angle_index + 64U) & 0xffU];
	const int32_t center_x2 = MATRIX_WIDTH - 1;
	const int32_t center_y2 = MATRIX_HEIGHT - 1;
	const struct led_rgb color = {
		.r = (LOGO_R * MATRIX_BRIGHTNESS_PERCENT) / 100,
		.g = (LOGO_G * MATRIX_BRIGHTNESS_PERCENT) / 100,
		.b = (LOGO_B * MATRIX_BRIGHTNESS_PERCENT) / 100,
	};

	memset(pixels, 0, sizeof(pixels));

	for (uint8_t y = 0; y < MATRIX_HEIGHT; y++) {
		for (uint8_t x = 0; x < MATRIX_WIDTH; x++) {
			if (!logo_pixel_on(x, y)) {
				continue;
			}

			const int32_t dx2 = (2 * x) - center_x2;
			const int32_t dy2 = (2 * y) - center_y2;
			const int32_t rx2 = center_x2 +
					    q15_round_shift((dx2 * cosv) - (dy2 * sinv));
			const int32_t ry2 = center_y2 +
					    q15_round_shift((dx2 * sinv) + (dy2 * cosv));
			const int32_t rx = div2_round(rx2);
			const int32_t ry = div2_round(ry2);

			if (rx < 0 || rx >= MATRIX_WIDTH || ry < 0 || ry >= MATRIX_HEIGHT) {
				continue;
			}

			pixels[matrix_index((uint8_t)rx, (uint8_t)ry)] = color;
		}
	}
}
#endif

static void push_frame(void)
{
	const int rc = led_strip_update_rgb(strip, pixels, STRIP_NUM_PIXELS);

	if (rc != 0) {
		LOG_ERR("LED strip update failed: %d", rc);
	}
}

static struct led_rgb scaled_rgb(uint8_t r, uint8_t g, uint8_t b)
{
	return scale_rgb_percent(r, g, b, MATRIX_BRIGHTNESS_PERCENT);
}

#if USB_STREAM_ENABLED
#define USB_FRAME_PAYLOAD_SIZE (MATRIX_PIXELS * 3U)
#define USB_HEADER_REST_SIZE 14U
#define USB_PROTO_VERSION 1U
#define USB_CMD_FRAME 1U
#define USB_CMD_CLEAR 2U
#define USB_CMD_BOOTSEL 3U
#define USB_CMD_INDEXED_RLE_FRAME 4U
#define USB_CMD_AGENT_STATUS 5U
#define USB_FRAME_QUEUE_TARGET_BYTES (1024U * 3U * 64U)
#define USB_FRAME_QUEUE_DEPTH_CALCULATED \
	(USB_FRAME_QUEUE_TARGET_BYTES / USB_FRAME_PAYLOAD_SIZE)
#if USB_FRAME_QUEUE_DEPTH_CALCULATED > 48U
#define USB_FRAME_QUEUE_DEPTH 48U
#elif USB_FRAME_QUEUE_DEPTH_CALCULATED < 4U
#define USB_FRAME_QUEUE_DEPTH 4U
#else
#define USB_FRAME_QUEUE_DEPTH USB_FRAME_QUEUE_DEPTH_CALCULATED
#endif
#define USB_RX_THREAD_STACK_SIZE 8192U
#define USB_RX_THREAD_PRIORITY 5U
/* 半包超时：主机 Ctrl+C 中断可能留下残缺帧（payload 未收完），
 * 超过该时间没有新字节即丢弃半包重新搜帧头，避免后续命令被吃掉。 */
#define USB_RX_PACKET_TIMEOUT_MS 250U
#define USB_INDEXED_RLE_HEADER_SIZE 4U
#define USB_INDEXED_RLE_FORMAT_8BIT 1U
#define USB_AGENT_STATUS_BASE_PAYLOAD_SIZE 4U
#define USB_AGENT_STATUS_QUOTA_PAYLOAD_SIZE 6U

#define AGENT_STATUS_IDLE 0U
#define AGENT_STATUS_THINKING 1U
#define AGENT_STATUS_RUNNING 2U
#define AGENT_STATUS_DONE 3U
#define AGENT_STATUS_ERROR 4U
#define AGENT_STATUS_WAITING 5U
#define AGENT_PROGRESS_NONE 255U
#define AGENT_QUOTA_NONE 255U
#define AGENT_STATUS_FLIP_X 1U

enum usb_rx_state {
	USB_RX_MAGIC,
	USB_RX_HEADER,
	USB_RX_PAYLOAD,
};

struct usb_frame_slot {
	uint16_t frame_ms;
	uint8_t brightness_percent;
	uint8_t rgb[USB_FRAME_PAYLOAD_SIZE];
};

static const uint8_t usb_magic[] = { 'P', 'F', 'R', 'M' };
static enum usb_rx_state usb_rx_state;
static uint8_t usb_magic_pos;
static uint8_t usb_header[USB_HEADER_REST_SIZE];
static uint8_t usb_header_pos;
static uint8_t usb_frame_buf[USB_FRAME_PAYLOAD_SIZE];
static uint8_t usb_decode_frame_buf[USB_FRAME_PAYLOAD_SIZE];
static uint8_t usb_play_frame_buf[USB_FRAME_PAYLOAD_SIZE];
static struct usb_frame_slot usb_frame_queue[USB_FRAME_QUEUE_DEPTH];
static size_t usb_queue_head;
static size_t usb_queue_tail;
static size_t usb_queue_count;
static uint32_t usb_payload_len;
static uint32_t usb_payload_pos;
static uint32_t usb_expected_checksum;
static uint8_t usb_cmd;
static uint8_t usb_brightness_percent;
static uint16_t usb_frame_ms;
static int64_t usb_rx_last_byte_ms;
static volatile bool usb_stream_active;
static volatile bool usb_clear_requested;
static volatile bool usb_agent_loop_active;
static volatile uint8_t usb_agent_loop_status;
static volatile uint8_t usb_agent_loop_progress;
static volatile uint8_t usb_agent_loop_quota_5h = AGENT_QUOTA_NONE;
static volatile uint8_t usb_agent_loop_quota_week = AGENT_QUOTA_NONE;
static volatile uint32_t usb_agent_loop_generation;

K_MUTEX_DEFINE(usb_queue_lock);

static uint16_t read_le16(const uint8_t *data)
{
	return (uint16_t)data[0] | ((uint16_t)data[1] << 8);
}

static uint32_t read_le32(const uint8_t *data)
{
	return (uint32_t)data[0] | ((uint32_t)data[1] << 8) |
	       ((uint32_t)data[2] << 16) | ((uint32_t)data[3] << 24);
}

static void usb_parser_reset(void)
{
	usb_rx_state = USB_RX_MAGIC;
	usb_magic_pos = 0;
	usb_header_pos = 0;
	usb_payload_pos = 0;
}

static uint32_t checksum_bytes(const uint8_t *data, size_t len)
{
	uint32_t sum = 0;

	for (size_t i = 0; i < len; i++) {
		sum += data[i];
	}

	return sum;
}

static void usb_queue_clear_locked(void)
{
	usb_queue_head = 0;
	usb_queue_tail = 0;
	usb_queue_count = 0;
}

static void usb_queue_clear(void)
{
	k_mutex_lock(&usb_queue_lock, K_FOREVER);
	usb_queue_clear_locked();
	k_mutex_unlock(&usb_queue_lock);
}

static void usb_agent_loop_stop(void)
{
	usb_agent_loop_active = false;
	usb_agent_loop_generation++;
}

static bool usb_queue_has_data(void)
{
	bool has_data;

	k_mutex_lock(&usb_queue_lock, K_FOREVER);
	has_data = usb_queue_count > 0;
	k_mutex_unlock(&usb_queue_lock);

	return has_data;
}

static void usb_enqueue_rgb_frame(const uint8_t *rgb_frame)
{
	k_mutex_lock(&usb_queue_lock, K_FOREVER);
	if (usb_queue_count >= USB_FRAME_QUEUE_DEPTH) {
		usb_queue_head = (usb_queue_head + 1U) % USB_FRAME_QUEUE_DEPTH;
		usb_queue_count--;
	}

	struct usb_frame_slot *slot = &usb_frame_queue[usb_queue_tail];

	slot->frame_ms = usb_frame_ms;
	slot->brightness_percent = usb_brightness_percent;
	memcpy(slot->rgb, rgb_frame, USB_FRAME_PAYLOAD_SIZE);
	usb_queue_tail = (usb_queue_tail + 1U) % USB_FRAME_QUEUE_DEPTH;
	usb_queue_count++;
	usb_stream_active = true;
	k_mutex_unlock(&usb_queue_lock);
}

static bool decode_indexed_rle_frame(const uint8_t *payload, uint32_t payload_len,
				     uint8_t *rgb_frame)
{
	if (payload_len < USB_INDEXED_RLE_HEADER_SIZE) {
		return false;
	}

	const uint16_t palette_count = (uint16_t)payload[0] + 1U;
	const uint8_t format = payload[1];
	const uint8_t reserved0 = payload[2];
	const uint8_t reserved1 = payload[3];

	if (format != USB_INDEXED_RLE_FORMAT_8BIT ||
	    reserved0 != 0U || reserved1 != 0U) {
		return false;
	}

	const size_t palette_offset = USB_INDEXED_RLE_HEADER_SIZE;
	const size_t palette_bytes = (size_t)palette_count * 3U;
	const size_t runs_offset = palette_offset + palette_bytes;

	if (payload_len < runs_offset) {
		return false;
	}

	size_t src = runs_offset;
	size_t pixel_index = 0;

	while (src + 1U < payload_len) {
		const uint8_t run_len = payload[src++];
		const uint8_t palette_index = payload[src++];

		if (run_len == 0U || palette_index >= palette_count ||
		    pixel_index + run_len > MATRIX_PIXELS) {
			return false;
		}

		const uint8_t *color =
			&payload[palette_offset + ((size_t)palette_index * 3U)];

		for (uint8_t i = 0; i < run_len; i++) {
			const size_t rgb_offset = pixel_index * 3U;

			rgb_frame[rgb_offset] = color[0];
			rgb_frame[rgb_offset + 1U] = color[1];
			rgb_frame[rgb_offset + 2U] = color[2];
			pixel_index++;
		}
	}

	return src == payload_len && pixel_index == MATRIX_PIXELS;
}

static void agent_clear_frame(uint8_t *rgb_frame)
{
	memset(rgb_frame, 0, USB_FRAME_PAYLOAD_SIZE);
}

static void agent_set_pixel(uint8_t *rgb_frame, int x, int y,
			    uint8_t r, uint8_t g, uint8_t b)
{
	if (x < 0 || x >= MATRIX_WIDTH || y < 0 || y >= MATRIX_HEIGHT) {
		return;
	}

#if AGENT_STATUS_FLIP_X
	x = MATRIX_WIDTH - 1 - x;
#endif

	const size_t offset = (((size_t)y * MATRIX_WIDTH) + (size_t)x) * 3U;

	rgb_frame[offset] = r;
	rgb_frame[offset + 1U] = g;
	rgb_frame[offset + 2U] = b;
}

static int agent_scale_x(int value)
{
	if (MATRIX_WIDTH <= 1) {
		return 0;
	}
	if (value <= 0) {
		return 0;
	}
	if (value >= 31) {
		return MATRIX_WIDTH - 1;
	}

	return (value * (MATRIX_WIDTH - 1) + 15) / 31;
}

static int agent_scale_y(int value)
{
	if (MATRIX_HEIGHT <= 1) {
		return 0;
	}
	if (value <= 0) {
		return 0;
	}
	if (value >= 31) {
		return MATRIX_HEIGHT - 1;
	}

	return (value * (MATRIX_HEIGHT - 1) + 15) / 31;
}

static uint8_t agent_scale_size(uint8_t size)
{
	const uint16_t base = MIN(MATRIX_WIDTH, MATRIX_HEIGHT);
	const uint16_t scaled = ((uint16_t)size * base + 16U) / 32U;

	return (uint8_t)MAX(1U, scaled);
}

static void agent_draw_raw_point(uint8_t *rgb_frame, int x, int y, uint8_t size,
				 uint8_t r, uint8_t g, uint8_t b)
{
	const int radius = size / 2U;

	for (int dy = -radius; dy <= radius; dy++) {
		for (int dx = -radius; dx <= radius; dx++) {
			agent_set_pixel(rgb_frame, x + dx, y + dy, r, g, b);
		}
	}
}

static void agent_draw_point(uint8_t *rgb_frame, int x, int y, uint8_t size,
			     uint8_t r, uint8_t g, uint8_t b)
{
	agent_draw_raw_point(rgb_frame, agent_scale_x(x), agent_scale_y(y),
			     agent_scale_size(size), r, g, b);
}

static void agent_draw_rect(uint8_t *rgb_frame, int x0, int y0, int x1, int y1,
			    uint8_t r, uint8_t g, uint8_t b)
{
	const int sx0 = agent_scale_x(MIN(x0, x1));
	const int sx1 = agent_scale_x(MAX(x0, x1));
	const int sy0 = agent_scale_y(MIN(y0, y1));
	const int sy1 = agent_scale_y(MAX(y0, y1));

	for (int y = sy0; y <= sy1; y++) {
		for (int x = sx0; x <= sx1; x++) {
			agent_set_pixel(rgb_frame, x, y, r, g, b);
		}
	}
}

static void agent_draw_box(uint8_t *rgb_frame, int x0, int y0, int x1, int y1,
			   uint8_t r, uint8_t g, uint8_t b)
{
	const int sx0 = agent_scale_x(MIN(x0, x1));
	const int sx1 = agent_scale_x(MAX(x0, x1));
	const int sy0 = agent_scale_y(MIN(y0, y1));
	const int sy1 = agent_scale_y(MAX(y0, y1));

	for (int x = sx0; x <= sx1; x++) {
		agent_set_pixel(rgb_frame, x, sy0, r, g, b);
		agent_set_pixel(rgb_frame, x, sy1, r, g, b);
	}
	for (int y = sy0; y <= sy1; y++) {
		agent_set_pixel(rgb_frame, sx0, y, r, g, b);
		agent_set_pixel(rgb_frame, sx1, y, r, g, b);
	}
}

static int agent_abs_int(int value)
{
	return value < 0 ? -value : value;
}

static void agent_draw_line(uint8_t *rgb_frame, int x0, int y0, int x1, int y1,
			    uint8_t width, uint8_t r, uint8_t g, uint8_t b)
{
	x0 = agent_scale_x(x0);
	y0 = agent_scale_y(y0);
	x1 = agent_scale_x(x1);
	y1 = agent_scale_y(y1);
	width = agent_scale_size(width);

	const int dx = agent_abs_int(x1 - x0);
	const int sx = x0 < x1 ? 1 : -1;
	const int dy = -agent_abs_int(y1 - y0);
	const int sy = y0 < y1 ? 1 : -1;
	int err = dx + dy;

	while (true) {
		agent_draw_raw_point(rgb_frame, x0, y0, width, r, g, b);
		if (x0 == x1 && y0 == y1) {
			break;
		}

		const int e2 = 2 * err;
		if (e2 >= dy) {
			err += dy;
			x0 += sx;
		}
		if (e2 <= dx) {
			err += dx;
			y0 += sy;
		}
	}
}

static uint16_t agent_frame_ms(uint8_t status)
{
	switch (status) {
	case AGENT_STATUS_IDLE:
		return 120U;
	case AGENT_STATUS_THINKING:
		return 80U;
	case AGENT_STATUS_RUNNING:
		return 85U;
	case AGENT_STATUS_DONE:
		return 75U;
	case AGENT_STATUS_ERROR:
		return 95U;
	case AGENT_STATUS_WAITING:
		return 110U;
	default:
		return 100U;
	}
}

static uint8_t agent_frame_count(uint8_t status)
{
	switch (status) {
	case AGENT_STATUS_IDLE:
		return 12U;
	case AGENT_STATUS_THINKING:
		return 16U;
	case AGENT_STATUS_RUNNING:
		return 14U;
	case AGENT_STATUS_DONE:
		return 12U;
	case AGENT_STATUS_ERROR:
		return 10U;
	case AGENT_STATUS_WAITING:
		return 12U;
	default:
		return 1U;
	}
}

static uint8_t agent_breath(uint8_t frame, uint8_t frame_count,
			    uint8_t low, uint8_t high)
{
	const uint8_t phase = frame % frame_count;
	const uint8_t half = frame_count / 2U;
	const uint8_t distance = phase <= half ? phase : frame_count - phase;
	const uint16_t scaled =
		((uint16_t)distance * 2U * (uint16_t)(high - low)) / frame_count;

	return low + (uint8_t)scaled;
}

static void agent_draw_progress(uint8_t *rgb_frame, uint8_t progress,
				uint8_t phase, uint8_t r, uint8_t g, uint8_t b)
{
	agent_draw_box(rgb_frame, 2, 27, 29, 29, 8, 18, 28);
	if (progress == AGENT_PROGRESS_NONE) {
		const uint8_t start = 2U + (phase % 20U);
		const uint8_t end = MIN(start + 7U, 29U);
		agent_draw_rect(rgb_frame, start, 27, end, 29, r, g, b);
		return;
	}

	const uint8_t width = (uint8_t)(((uint16_t)27U * progress) / 100U);
	if (width > 0U) {
		agent_draw_rect(rgb_frame, 2, 27, 2 + width, 29, r, g, b);
	}
}

static void agent_draw_quota_bar(uint8_t *rgb_frame, uint8_t y, uint8_t quota,
				 uint8_t r, uint8_t g, uint8_t b)
{
	if (quota == AGENT_QUOTA_NONE) {
		return;
	}

	uint8_t fill_r = r;
	uint8_t fill_g = g;
	uint8_t fill_b = b;

	if (quota <= 10U) {
		fill_r = 255U;
		fill_g = 18U;
		fill_b = 0U;
	} else if (quota <= 25U) {
		fill_r = 255U;
		fill_g = 135U;
		fill_b = 0U;
	}

	const uint16_t fill_width =
		((uint16_t)quota * MATRIX_WIDTH + 99U) / 100U;
	for (uint16_t x = 0; x < fill_width; x++) {
		agent_set_pixel(rgb_frame, x, y, fill_r, fill_g, fill_b);
	}
}

static void agent_draw_quota_bars(uint8_t *rgb_frame, uint8_t quota_5h,
				  uint8_t quota_week)
{
	agent_draw_quota_bar(rgb_frame, MATRIX_HEIGHT - 2U, quota_5h,
			     0, 150, 255);
	agent_draw_quota_bar(rgb_frame, MATRIX_HEIGHT - 1U, quota_week,
			     80, 235, 40);
}

static void agent_render_frame(uint8_t *rgb_frame, uint8_t status,
			       uint8_t progress, uint8_t quota_5h,
			       uint8_t quota_week, uint8_t frame)
{
	static const uint8_t ring_x[8] = { 26, 23, 16, 8, 5, 8, 16, 23 };
	static const uint8_t ring_y[8] = { 16, 23, 26, 23, 16, 8, 5, 8 };
	const uint8_t frame_count = agent_frame_count(status);

	agent_clear_frame(rgb_frame);

	switch (status) {
	case AGENT_STATUS_IDLE: {
		const uint8_t glow = agent_breath(frame, frame_count, 12, 80);
		agent_draw_box(rgb_frame, 3, 3, 28, 28, 0, glow, 46);
		agent_draw_box(rgb_frame, 11, 11, 20, 20, 0, glow, 80);
		break;
	}
	case AGENT_STATUS_THINKING:
		agent_draw_box(rgb_frame, 4, 4, 27, 27, 4, 34, 46);
		for (uint8_t dot = 0; dot < 8U; dot++) {
			const uint8_t age = (dot + 8U - (frame % 8U)) % 8U;
			const uint8_t intensity = (uint8_t)MAX(30, 220 - (age * 26));
			agent_draw_point(rgb_frame, ring_x[dot], ring_y[dot], 3,
					 0, intensity, MIN(255, intensity + 25));
		}
		agent_draw_line(rgb_frame, 11, 16, 20, 16, 1, 0, 90, 130);
		agent_draw_line(rgb_frame, 16, 11, 16, 20, 1, 0, 90, 130);
		break;
	case AGENT_STATUS_RUNNING: {
		const uint8_t sweep = 3U + ((frame * 2U) % 24U);
		agent_draw_box(rgb_frame, 2, 2, 29, 25, 0, 40, 95);
		agent_draw_line(rgb_frame, sweep, 4, sweep + 5U, 24, 2, 0, 90, 180);
		agent_draw_line(rgb_frame, 4, 22, 10, 15, 2, 0, 125, 255);
		agent_draw_line(rgb_frame, 10, 15, 15, 19, 2, 0, 125, 255);
		agent_draw_line(rgb_frame, 15, 19, 22, 9, 2, 0, 125, 255);
		agent_draw_line(rgb_frame, 22, 9, 27, 13, 2, 0, 125, 255);
		agent_draw_progress(rgb_frame, progress, frame * 2U, 0, 135, 255);
		break;
	}
	case AGENT_STATUS_DONE: {
		const uint8_t glow = agent_breath(frame, frame_count, 65, 230);
		agent_draw_box(rgb_frame, 3, 3, 28, 28, 0, glow, 30);
		agent_draw_line(rgb_frame, 7, 16, 13, 22, 3, 0, glow, 28);
		agent_draw_line(rgb_frame, 13, 22, 25, 9, 3, 0, glow, 28);
		break;
	}
	case AGENT_STATUS_ERROR: {
		const uint8_t red = (frame & 1U) == 0U ? 255U : 80U;
		agent_draw_box(rgb_frame, 3, 3, 28, 28, red, 0, 0);
		agent_draw_line(rgb_frame, 8, 8, 24, 24, 3, red, 0, 0);
		agent_draw_line(rgb_frame, 24, 8, 8, 24, 3, red, 0, 0);
		break;
	}
	case AGENT_STATUS_WAITING: {
		const uint8_t amber = agent_breath(frame, frame_count, 60, 235);
		agent_draw_box(rgb_frame, 3, 3, 28, 28, amber, 120, 0);
		agent_draw_line(rgb_frame, 11, 10, 14, 7, 2, amber, 150, 0);
		agent_draw_line(rgb_frame, 14, 7, 19, 7, 2, amber, 150, 0);
		agent_draw_line(rgb_frame, 19, 7, 22, 10, 2, amber, 150, 0);
		agent_draw_line(rgb_frame, 22, 10, 22, 14, 2, amber, 150, 0);
		agent_draw_line(rgb_frame, 22, 14, 16, 18, 2, amber, 150, 0);
		agent_draw_line(rgb_frame, 16, 18, 16, 21, 2, amber, 150, 0);
		agent_draw_point(rgb_frame, 16, 25, 3, amber, 150, 0);
		break;
	}
	default:
		break;
	}

	agent_draw_quota_bars(rgb_frame, quota_5h, quota_week);
}

static void usb_enqueue_agent_cycles(uint8_t status, uint8_t progress,
				     uint8_t quota_5h, uint8_t quota_week,
				     uint8_t cycles, uint32_t generation)
{
	usb_frame_ms = agent_frame_ms(status);

	for (uint8_t loop = 0; loop < cycles; loop++) {
		for (uint8_t frame = 0; frame < agent_frame_count(status); frame++) {
			if (!usb_agent_loop_active ||
			    usb_agent_loop_generation != generation) {
				return;
			}
			agent_render_frame(usb_decode_frame_buf, status, progress,
					   quota_5h, quota_week, frame);
			if (!usb_agent_loop_active ||
			    usb_agent_loop_generation != generation) {
				return;
			}
			usb_enqueue_rgb_frame(usb_decode_frame_buf);
		}
	}
}

static void usb_enqueue_agent_status(const uint8_t *payload, uint32_t payload_len)
{
	const uint8_t status = payload[0];
	const uint8_t progress = payload[1];
	uint8_t repeat = payload[2];
	uint8_t quota_5h = usb_agent_loop_quota_5h;
	uint8_t quota_week = usb_agent_loop_quota_week;

	if (payload_len >= USB_AGENT_STATUS_QUOTA_PAYLOAD_SIZE) {
		quota_5h = payload[4];
		quota_week = payload[5];
	}

	if (status > AGENT_STATUS_WAITING ||
	    (progress != AGENT_PROGRESS_NONE && progress > 100U) ||
	    (quota_5h != AGENT_QUOTA_NONE && quota_5h > 100U) ||
	    (quota_week != AGENT_QUOTA_NONE && quota_week > 100U)) {
		LOG_WRN("Invalid Agent status payload");
		return;
	}

	if (repeat == 0U) {
		repeat = 1U;
	}
	if (repeat > 3U) {
		repeat = 3U;
	}

	usb_queue_clear();
	usb_agent_loop_status = status;
	usb_agent_loop_progress = progress;
	usb_agent_loop_quota_5h = quota_5h;
	usb_agent_loop_quota_week = quota_week;
	usb_agent_loop_generation++;
	const uint32_t generation = usb_agent_loop_generation;
	usb_agent_loop_active = true;
	usb_enqueue_agent_cycles(status, progress, quota_5h, quota_week,
				 repeat, generation);
}

static bool usb_pop_frame(uint8_t *rgb, uint8_t *brightness_percent,
			  uint16_t *frame_ms)
{
	bool popped = false;

	k_mutex_lock(&usb_queue_lock, K_FOREVER);
	if (usb_queue_count > 0) {
		const struct usb_frame_slot *slot = &usb_frame_queue[usb_queue_head];

		*frame_ms = slot->frame_ms;
		*brightness_percent = slot->brightness_percent;
		memcpy(rgb, slot->rgb, USB_FRAME_PAYLOAD_SIZE);
		usb_queue_head = (usb_queue_head + 1U) % USB_FRAME_QUEUE_DEPTH;
		usb_queue_count--;
		popped = true;
	}
	k_mutex_unlock(&usb_queue_lock);

	return popped;
}

static void render_usb_frame(const uint8_t *rgb_frame, uint8_t brightness_percent)
{
	size_t offset = 0;

	for (uint8_t y = 0; y < MATRIX_HEIGHT; y++) {
		for (uint8_t x = 0; x < MATRIX_WIDTH; x++) {
			const uint8_t r = rgb_frame[offset++];
			const uint8_t g = rgb_frame[offset++];
			const uint8_t b = rgb_frame[offset++];

			pixels[matrix_index(x, y)] =
				scale_rgb_percent(r, g, b, brightness_percent);
		}
	}

	push_frame();
}

static void request_usb_clear(void)
{
	usb_agent_loop_stop();
	usb_queue_clear();
	usb_clear_requested = true;
	usb_stream_active = false;
}

static void reboot_to_bootsel(void)
{
	LOG_INF("USB command: reboot to BOOTSEL");
	k_sleep(K_MSEC(50));
	reset_usb_boot(0, 0);
	CODE_UNREACHABLE;
}

static bool usb_header_valid(void)
{
	const uint8_t version = usb_header[0];
	const uint8_t reserved = usb_header[3];
	const uint16_t frame_ms = read_le16(&usb_header[4]);

	usb_cmd = usb_header[1];
	usb_brightness_percent = usb_header[2];
	usb_frame_ms = frame_ms;
	usb_payload_len = read_le32(&usb_header[6]);
	usb_expected_checksum = read_le32(&usb_header[10]);

	if (version != USB_PROTO_VERSION || reserved != 0U ||
	    usb_brightness_percent > 100U) {
		return false;
	}

	if (usb_cmd == USB_CMD_FRAME) {
		return usb_payload_len == USB_FRAME_PAYLOAD_SIZE;
	}

	if (usb_cmd == USB_CMD_INDEXED_RLE_FRAME) {
		return usb_payload_len >= USB_INDEXED_RLE_HEADER_SIZE &&
		       usb_payload_len <= USB_FRAME_PAYLOAD_SIZE;
	}

	if (usb_cmd == USB_CMD_AGENT_STATUS) {
		return usb_payload_len == USB_AGENT_STATUS_BASE_PAYLOAD_SIZE ||
		       usb_payload_len == USB_AGENT_STATUS_QUOTA_PAYLOAD_SIZE;
	}

	if (usb_cmd == USB_CMD_CLEAR) {
		return usb_payload_len == 0U;
	}

	if (usb_cmd == USB_CMD_BOOTSEL) {
		return usb_payload_len == 0U;
	}

	return false;
}

static void usb_frame_complete(void)
{
	const uint32_t actual_checksum = checksum_bytes(usb_frame_buf, usb_payload_len);

	if (actual_checksum == usb_expected_checksum) {
		if (usb_cmd == USB_CMD_FRAME) {
			usb_agent_loop_stop();
			usb_enqueue_rgb_frame(usb_frame_buf);
		} else if (usb_cmd == USB_CMD_INDEXED_RLE_FRAME) {
			if (decode_indexed_rle_frame(usb_frame_buf, usb_payload_len,
						     usb_decode_frame_buf)) {
				usb_agent_loop_stop();
				usb_enqueue_rgb_frame(usb_decode_frame_buf);
			} else {
				LOG_WRN("Invalid indexed-RLE USB frame payload");
			}
		} else if (usb_cmd == USB_CMD_AGENT_STATUS) {
			usb_enqueue_agent_status(usb_frame_buf, usb_payload_len);
		}
	} else {
		LOG_WRN("USB frame checksum mismatch: got 0x%08x expected 0x%08x",
			actual_checksum, usb_expected_checksum);
	}

	usb_parser_reset();
}

static void usb_feed_byte(uint8_t byte)
{
	usb_rx_last_byte_ms = k_uptime_get();

	switch (usb_rx_state) {
	case USB_RX_MAGIC:
		if (byte == usb_magic[usb_magic_pos]) {
			usb_magic_pos++;
			if (usb_magic_pos == sizeof(usb_magic)) {
				usb_rx_state = USB_RX_HEADER;
				usb_header_pos = 0;
			}
		} else {
			usb_magic_pos = (byte == usb_magic[0]) ? 1U : 0U;
		}
		break;

	case USB_RX_HEADER:
		usb_header[usb_header_pos++] = byte;
		if (usb_header_pos == sizeof(usb_header)) {
			if (!usb_header_valid()) {
				LOG_WRN("Invalid USB frame header");
				usb_parser_reset();
				break;
			}

			if (usb_cmd == USB_CMD_CLEAR) {
				request_usb_clear();
				usb_parser_reset();
				break;
			}

			if (usb_cmd == USB_CMD_BOOTSEL) {
				reboot_to_bootsel();
			}

			usb_rx_state = USB_RX_PAYLOAD;
			usb_payload_pos = 0;
		}
		break;

	case USB_RX_PAYLOAD:
		usb_frame_buf[usb_payload_pos++] = byte;
		if (usb_payload_pos == usb_payload_len) {
			usb_frame_complete();
		}
		break;
	}
}

static void usb_stream_service(void)
{
	uint8_t byte;

	if (!device_is_ready(usb_cdc)) {
		return;
	}

	while (uart_poll_in(usb_cdc, &byte) == 0) {
		usb_feed_byte(byte);
	}
}

static bool usb_playback_service(void)
{
	uint8_t brightness_percent;
	uint16_t frame_ms;

	if (usb_clear_requested) {
		usb_clear_requested = false;
		memset(pixels, 0, sizeof(pixels));
		push_frame();
		return false;
	}

	if (!usb_stream_active) {
		return false;
	}

	if (!usb_pop_frame(usb_play_frame_buf, &brightness_percent, &frame_ms)) {
		if (usb_agent_loop_active) {
			const uint8_t status = usb_agent_loop_status;
			const uint8_t progress = usb_agent_loop_progress;
			const uint8_t quota_5h = usb_agent_loop_quota_5h;
			const uint8_t quota_week = usb_agent_loop_quota_week;
			const uint32_t generation = usb_agent_loop_generation;

			usb_enqueue_agent_cycles(status, progress, quota_5h, quota_week,
						 1U, generation);
		}
		if (!usb_pop_frame(usb_play_frame_buf, &brightness_percent, &frame_ms)) {
			k_sleep(K_MSEC(1));
			return true;
		}
	}

	const int64_t frame_start = k_uptime_get();

	render_usb_frame(usb_play_frame_buf, brightness_percent);

	if (frame_ms > 0U) {
		while (true) {
			const int64_t elapsed_ms = k_uptime_get() - frame_start;

			if (elapsed_ms >= frame_ms || usb_clear_requested) {
				break;
			}
			k_sleep(K_MSEC(1));
		}
	}

	return true;
}

static void usb_rx_thread(void *unused1, void *unused2, void *unused3)
{
	ARG_UNUSED(unused1);
	ARG_UNUSED(unused2);
	ARG_UNUSED(unused3);

	usb_parser_reset();

	while (true) {
		usb_stream_service();

		if (usb_rx_state == USB_RX_HEADER || usb_rx_state == USB_RX_PAYLOAD) {
			if ((k_uptime_get() - usb_rx_last_byte_ms) >
			    USB_RX_PACKET_TIMEOUT_MS) {
				LOG_WRN("USB frame incomplete, resyncing");
				usb_parser_reset();
			}
		}

		k_sleep(K_MSEC(1));
	}
}

K_THREAD_DEFINE(usb_rx_tid, USB_RX_THREAD_STACK_SIZE, usb_rx_thread,
		NULL, NULL, NULL, USB_RX_THREAD_PRIORITY, 0, 0);

static bool wait_with_usb(uint32_t duration_ms)
{
	const int64_t end_ms = k_uptime_get() + duration_ms;

	while (k_uptime_get() < end_ms) {
		if (usb_stream_active || usb_queue_has_data()) {
			return true;
		}
		k_sleep(K_MSEC(5));
	}

	return false;
}
#else
static void usb_stream_service(void)
{
}

static bool usb_playback_service(void)
{
	return false;
}

static bool wait_with_usb(uint32_t duration_ms)
{
	k_sleep(K_MSEC(duration_ms));
	return false;
}
#endif

#if PIXEL_FLOW_MEDIA_FRAME_COUNT > 0
static void render_media_frame(size_t frame_index)
{
	for (uint8_t y = 0; y < MATRIX_HEIGHT; y++) {
		for (uint8_t x = 0; x < MATRIX_WIDTH; x++) {
			const uint8_t *rgb = pixel_flow_media_frames[frame_index][y][x];

			pixels[matrix_index(x, y)] = scaled_rgb(rgb[0], rgb[1], rgb[2]);
		}
	}
}

static void play_media_loop(void)
{
	size_t frame_index = 0;

	while (true) {
		render_media_frame(frame_index);
		push_frame();

		frame_index++;
		if (frame_index >= PIXEL_FLOW_MEDIA_FRAME_COUNT) {
			frame_index = 0;
		}

		if (PIXEL_FLOW_MEDIA_FRAME_MS > 0) {
			if (wait_with_usb(PIXEL_FLOW_MEDIA_FRAME_MS)) {
				return;
			}
		} else {
			k_yield();
		}
	}
}
#endif

#if PIXEL_FLOW_MEDIA_FRAME_COUNT == 0
static void show_startup_test(void)
{
	if (STARTUP_TEST_MS == 0) {
		return;
	}

	const struct led_rgb green = scaled_rgb(0, 220, 0);

	for (uint16_t i = 0; i < STRIP_NUM_PIXELS; i++) {
		pixels[i] = green;
	}

	push_frame();
	if (wait_with_usb(STARTUP_TEST_MS)) {
		return;
	}

	memset(pixels, 0, sizeof(pixels));

	for (uint8_t y = 0; y < MATRIX_HEIGHT; y++) {
		for (uint8_t x = 0; x < MATRIX_WIDTH; x++) {
			struct led_rgb color;

			if (x < 8) {
				color = scaled_rgb(220, 0, 0);
			} else if (x < 16) {
				color = scaled_rgb(220, 180, 0);
			} else if (x < 24) {
				color = scaled_rgb(0, 220, 0);
			} else {
				color = scaled_rgb(0, 80, 220);
			}

			pixels[matrix_index(x, y)] = color;
		}
	}

	push_frame();
	(void)wait_with_usb(STARTUP_TEST_MS);
}

#if EMBEDDED_LOGO_ENABLED
static bool show_upright_logo(uint32_t duration_ms)
{
	render_logo(0);
	push_frame();
	return wait_with_usb(duration_ms);
}

static bool spin_once(void)
{
	const int64_t start_ms = k_uptime_get();

	while (true) {
		const int64_t frame_start = k_uptime_get();
		const uint32_t elapsed_ms = (uint32_t)(frame_start - start_ms);

		if (elapsed_ms >= SPIN_MS) {
			break;
		}

		render_logo(angle_index_for_elapsed(elapsed_ms));
		push_frame();
#if USB_STREAM_ENABLED
		if (usb_stream_active) {
			return true;
		}
#endif

		const int64_t frame_elapsed = k_uptime_get() - frame_start;
		const int32_t sleep_ms = TARGET_FRAME_MS - (int32_t)frame_elapsed;

		if (sleep_ms > 0) {
			if (wait_with_usb((uint32_t)sleep_ms)) {
				return true;
			}
		} else {
			k_yield();
		}
	}

	render_logo(0);
	push_frame();
	return false;
}
#else
static void render_matrix_test_pattern(uint8_t phase)
{
	const uint16_t max_x = MATRIX_WIDTH > 1 ? MATRIX_WIDTH - 1U : 1U;
	const uint16_t max_y = MATRIX_HEIGHT > 1 ? MATRIX_HEIGHT - 1U : 1U;
	const uint8_t scan_x = phase % MATRIX_WIDTH;

	memset(pixels, 0, sizeof(pixels));

	for (uint8_t y = 0; y < MATRIX_HEIGHT; y++) {
		for (uint8_t x = 0; x < MATRIX_WIDTH; x++) {
			const uint8_t r = (uint8_t)(((uint16_t)x * 160U) / max_x);
			const uint8_t g = (uint8_t)(((uint16_t)y * 180U) / max_y);
			uint8_t b = 24U;

			if (x == scan_x || y == (phase % MATRIX_HEIGHT)) {
				b = 220U;
			}

			pixels[matrix_index(x, y)] = scaled_rgb(r, g, b);
		}
	}
}

static bool show_matrix_test_pattern(uint32_t duration_ms)
{
	const int64_t start_ms = k_uptime_get();
	uint8_t phase = 0;

	while (true) {
		const int64_t frame_start = k_uptime_get();
		const uint32_t elapsed_ms = (uint32_t)(frame_start - start_ms);

		if (elapsed_ms >= duration_ms) {
			return false;
		}

		render_matrix_test_pattern(phase++);
		push_frame();
#if USB_STREAM_ENABLED
		if (usb_stream_active) {
			return true;
		}
#endif

		const int64_t frame_elapsed = k_uptime_get() - frame_start;
		const int32_t sleep_ms = TARGET_FRAME_MS - (int32_t)frame_elapsed;

		if (sleep_ms > 0) {
			if (wait_with_usb((uint32_t)sleep_ms)) {
				return true;
			}
		} else {
			k_yield();
		}
	}
}
#endif
#endif

int main(void)
{
	if (!device_is_ready(strip)) {
		LOG_ERR("LED strip device %s is not ready", strip->name);
		return 0;
	}

	LOG_INF("Pixel Flow logo: %ux%u, %u LEDs, GP28, brightness %u%%",
		MATRIX_WIDTH, MATRIX_HEIGHT, STRIP_NUM_PIXELS,
		MATRIX_BRIGHTNESS_PERCENT);

#if USB_STREAM_ENABLED
	LOG_INF("Pixel Flow USB frame stream enabled, queue depth %u",
		USB_FRAME_QUEUE_DEPTH);
	uart_irq_rx_enable(usb_cdc);
#endif

#if PIXEL_FLOW_MEDIA_FRAME_COUNT > 0
	LOG_INF("Pixel Flow media: %u frame(s), %ux%u, %u ms/frame",
		PIXEL_FLOW_MEDIA_FRAME_COUNT, PIXEL_FLOW_MEDIA_WIDTH,
		PIXEL_FLOW_MEDIA_HEIGHT, PIXEL_FLOW_MEDIA_FRAME_MS);
	while (true) {
		if (usb_playback_service()) {
			continue;
		}
		play_media_loop();
	}
#else
	show_startup_test();

	while (true) {
		if (usb_playback_service()) {
			continue;
		}

#if EMBEDDED_LOGO_ENABLED
		if (show_upright_logo(HOLD_MS)) {
			continue;
		}
		if (spin_once()) {
			continue;
		}
		(void)show_upright_logo(HOLD_MS);
#else
		(void)show_matrix_test_pattern(HOLD_MS + SPIN_MS + HOLD_MS);
#endif
	}
#endif

	return 0;
}
