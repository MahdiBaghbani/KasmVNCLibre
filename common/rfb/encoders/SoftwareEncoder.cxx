/* Copyright (C) 2025 Kasm.  All Rights Reserved.
*
 * This is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This software is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this software; if not, write to the Free Software
 * Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA  02111-1307,
 * USA.
 */
#include "SoftwareEncoder.h"
#include "KasmVideoConstants.h"
#include <rfb/LogWriter.h>
#include <rfb/SConnection.h>
#include <rfb/ServerCore.h>
#include <rfb/encodings.h>
#include <rfb/ffmpeg.h>
#include <fmt/format.h>
#include <rfb/encoders/utils.h>
#include <libyuv.h>
#include "EncoderConfiguration.h"

static rfb::LogWriter vlog("SoftwareEncoder");

namespace rfb {
    SoftwareEncoder::SoftwareEncoder(Screen layout_, const FFmpeg &ffmpeg_, SConnection *conn, KasmVideoEncoders::Encoder encoder_,
                                             VideoEncoderParams params) :
        VideoEncoder(layout_.id, conn), layout(layout_),
        ffmpeg(ffmpeg_), encoder(encoder_), current_params(params), msg_codec_id(KasmVideoEncoders::to_msg_id(encoder)),
        msg_codec_type_id(pseudoEncodingStreamingModeJpegWebp - KasmVideoEncoders::to_encoding(encoder)) {
        const auto *enc_name = KasmVideoEncoders::to_string(encoder);
        codec = ffmpeg.avcodec_find_encoder_by_name(enc_name);
        if (!codec)
            throw std::runtime_error(fmt::format("Could not find {} encoder", enc_name));

        auto *frame = ffmpeg.av_frame_alloc();
        if (!frame) {
            throw std::runtime_error("Cannot allocate AVFrame");
        }
        frame_guard.reset(frame);

        auto *pkt = ffmpeg.av_packet_alloc();
        if (!pkt)
            throw std::runtime_error("Could not allocate packet");

        pkt_guard.reset(pkt);
    }

    bool SoftwareEncoder::isSupported() const {
        return conn->cp.supportsEncoding(encodingKasmVideo);
    }

    bool SoftwareEncoder::render(const PixelBuffer *pb, bool forceKeyFrame) {
        // compress
        int stride;

        const auto rect = layout.dimensions;
        const auto *buffer = pb->getBuffer(rect, &stride);

        const int width = rect.width();
        const int height = rect.height();
        auto *frame = frame_guard.get();

        int dst_width = width;
        int dst_height = height;

        if (width % 2 != 0)
            dst_width = width & ~1;

        if (height % 2 != 0)
            dst_height = height & ~1;

        VideoEncoderParams params{dst_width,
                                  dst_height,
                                  static_cast<uint8_t>(Server::frameRate),
                                  static_cast<uint8_t>(Server::groupOfPicture),
                                  static_cast<uint8_t>(Server::videoQualityCRFCQP)};

        if (current_params != params) {
            bpp = pb->getPF().bpp >> 3;
            if (!init(width, height, params)) {
                vlog.error("Failed to initialize encoder: %s", error.c_str());
                return false;
            }

            frame = frame_guard.get();
        } else {
            frame->pict_type = AV_PICTURE_TYPE_NONE;
        }

        if (forceKeyFrame)
            frame->pict_type = AV_PICTURE_TYPE_I;

        const int src_stride_bytes = stride * bpp;
        int err = libyuv::ARGBToI420(buffer,
            src_stride_bytes,
            frame->data[0],
            frame->linesize[0],
            frame->data[1],
            frame->linesize[1],
            frame->data[2],
            frame->linesize[2],
            dst_width,
            dst_height);
        if (err != 0) {
            error = fmt::format("libyuv::ARGBToI420 failed with code {}", err);
            return false;
        }

        frame->pts = pts++;

        if (err = ffmpeg.avcodec_send_frame(ctx_guard.get(), frame); err < 0) {
            error = "cannot send the frame: " + ffmpeg.get_error_description(err);
            return false;
        }

        auto *pkt = pkt_guard.get();

        err = ffmpeg.avcodec_receive_packet(ctx_guard.get(), pkt);
        if (err == AVERROR(EAGAIN) || err == AVERROR_EOF) {
            // Trying one more time
            err = ffmpeg.avcodec_send_frame(ctx_guard.get(), nullptr);
            err = ffmpeg.avcodec_receive_packet(ctx_guard.get(), pkt);
        }

        // Nothing is written for a failed frame: the caller sends this update as images.
        if (err < 0) {
            error = "cannot receive a packet: " + ffmpeg.get_error_description(err);
            return false;
        }

        // The KasmVideo rect length is a 22-bit compact value.
        if (pkt->size > 0x3FFFFF) {
            error = fmt::format("frame over 4 MiB ({} bytes)", pkt->size);
            ffmpeg.av_packet_unref(pkt);
            return false;
        }

        if (pkt->flags & AV_PKT_FLAG_KEY)
            DEBUG_LOG(vlog, "Key frame %ld", frame->pts);

        return true;
    }

    void SoftwareEncoder::writeRect(const PixelBuffer *pb, const Palette &palette) {
        auto *pkt = pkt_guard.get();

        auto *os = conn->getOutStream(conn->cp.supportsUdp);
        os->writeU8(layout.id);
        os->writeU8(msg_codec_id);
        os->writeU8(msg_codec_type_id);
        os->writeU8(pkt->flags & AV_PKT_FLAG_KEY);
        encoders::write_compact(os, pkt->size);
        os->writeBytes(&pkt->data[0], pkt->size);
        DEBUG_LOG(vlog, "Screen id %d, codec %d, frame size:  %d", layout.id, msg_codec_id, pkt->size);

        ffmpeg.av_packet_unref(pkt);
    }

    void SoftwareEncoder::writeSolidRect(int width, int height, const PixelFormat &pf, const rdr::U8 *colour) {}

    bool SoftwareEncoder::configure(const FFmpeg &ffmpeg, AVCodecContext *ctx, KasmVideoEncoders::Encoder encoder,
        const VideoEncoderParams &params, std::string &err) {
        ctx->time_base = {1, params.frame_rate};
        ctx->framerate = {params.frame_rate, 1};
        ctx->gop_size = params.group_of_picture; // interval between I-frames
        ctx->width = params.width;
        ctx->height = params.height;
        ctx->coded_width = params.width;
        ctx->coded_height = params.height;
        ctx->pix_fmt = AV_PIX_FMT_YUV420P;
        ctx->max_b_frames = 0; // No B-frames for immediate output
        ctx->profile = EncoderConfiguration::get_configuration(encoder).profile;

        const char *preset = Server::videoPreset;
        const auto set = [&](const char *name, const char *value) {
            if (ffmpeg.av_opt_set(ctx->priv_data, name, value, 0) >= 0)
                return true;
            err = fmt::format("cannot set {} to {}", name, value);
            return false;
        };

        if (encoder == KasmVideoEncoders::Encoder::av1_software) {
            if (!set("preset", "12") || !set("svtav1-params", "rtc=1"))
                return false;
        } else if (!set("tune", "zerolatency") || !set("preset", preset))
            return false;

        if (ffmpeg.av_opt_set_int(ctx->priv_data, "crf", params.quality, 0) < 0) {
            err = fmt::format("cannot set crf to {}", params.quality);
            return false;
        }

        // x264 slice threads; 0 leaves x264's own choice (auto).
        if (const int threads = Server::videoThreads; threads > 0) {
            ctx->thread_count = threads;
            ctx->thread_type = FF_THREAD_SLICE;
        }

        return true;
    }

    bool SoftwareEncoder::init(int width, int height, VideoEncoderParams params) {
        current_params = params;
        vlog.debug("FRAME RESIZE (%d, %d): RATE: %d, GOP: %d, QUALITY: %d", width, height, current_params.frame_rate, current_params.group_of_picture, current_params.quality);

        auto *ctx = ffmpeg.avcodec_alloc_context3(codec);
        if (!ctx) {
            error = "cannot allocate AVCodecContext";
            return false;
        }

        ctx_guard.reset(ctx);

        if (!configure(ffmpeg, ctx, encoder, current_params, error))
            return false;

        auto *frame = frame_guard.get();

        ffmpeg.av_frame_unref(frame);
        frame->format = ctx_guard->pix_fmt;
        frame->width = current_params.width;
        frame->height = current_params.height;
        frame->pict_type = AV_PICTURE_TYPE_I;

        if (ffmpeg.av_frame_get_buffer(frame, 0) < 0) {
            error = "cannot allocate frame data";
            return false;
        }

        if (const int err = ffmpeg.avcodec_open2(ctx_guard.get(), codec, nullptr); err < 0) {
            error = "cannot open the codec: " + ffmpeg.get_error_description(err);
            return false;
        }

        return true;
    }
} // namespace rfb
