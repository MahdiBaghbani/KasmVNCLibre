/* Copyright (C) 2025 Kasm Technologies Corp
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

#pragma once

#include <dlfcn.h>
#include <memory>
#include <string>

extern "C" {
#include <libavcodec/avcodec.h>
}

#define STR_HELPER(x) #x
#define STR(x) STR_HELPER(x)
#define CONCAT_STR(a, b) a b

#define D_LOOKUP_SYM(handle, name)                                                                                     \
    [](auto handle, auto *sym_name) -> auto {                                                                          \
        auto *sym = reinterpret_cast<name##_func>(dlsym(handle, sym_name));                                            \
        if (!sym)                                                                                                      \
            throw std::runtime_error("Failed to load symbol "s + sym_name);                                            \
        return sym;                                                                                                    \
    }(handle, STR(name))

class FFmpeg final {
    struct AVFrameDeleter {
        void operator()(AVFrame *frame) const {
            av_frame_free(&frame);
        }
    };

    struct AVPacketDeleter {
        void operator()(AVPacket *pkt) const {
            av_packet_free(&pkt);
        }
    };

    struct AVCodecContextDeleter {
        void operator()(AVCodecContext *ctx) const {
            avcodec_free_context(&ctx);
        }
    };

#define DEFINE_GUARD(name, type) using name##Guard = std::unique_ptr<type, type##Deleter>;

    // libavutil
    using av_frame_free_func = void (*)(AVFrame **);
    using av_frame_alloc_func = AVFrame *(*) ();
    using av_frame_get_buffer_func = int (*)(AVFrame *frame, int align);
    using av_frame_unref_func = void (*)(AVFrame *frame);
    using av_opt_set_func = int (*)(void *obj, const char *name, const char *val, int search_flags);
    using av_opt_set_int_func = int (*)(void *obj, const char *name, int64_t val, int search_flags);
    using av_strerror_func = int (*)(int errnum, char *errbuf, size_t errbuf_size);
    using av_log_set_level_func = void (*)(int level);
    using av_log_set_callback_func = void (*)(void (*callback)(void *, int, const char *, va_list));

    // libavcodec
    using avcodec_version_func = const unsigned (*) ();
    using avcodec_configuration_func = const char *(*) ();
    using avcodec_free_context_func = void (*)(AVCodecContext **);
    using av_packet_free_func = void (*)(AVPacket **);
    using avcodec_find_encoder_by_name_func = const AVCodec *(*) (const char *name);
    using avcodec_alloc_context3_func = AVCodecContext *(*) (const AVCodec *codec);
    using avcodec_open2_func = int (*)(AVCodecContext *avctx, const AVCodec *codec, AVDictionary **options);
    using av_packet_alloc_func = AVPacket *(*) ();
    using avcodec_send_frame_func = int (*)(AVCodecContext *avctx, const AVFrame *frame);
    using avcodec_receive_packet_func = int (*)(AVCodecContext *avctx, AVPacket *avpkt);
    using av_packet_unref_func = void (*)(AVPacket *pkt);

    struct DlHandler {
        void operator()(void *handle) const {
            dlclose(handle);
        }
    };

    using DlHandlerGuard = std::unique_ptr<void, DlHandler>;

    // libavutil
    static inline av_frame_free_func av_frame_free_f{};
    av_frame_alloc_func av_frame_alloc_f{};
    av_frame_get_buffer_func av_frame_get_buffer_f{};
    av_frame_unref_func av_frame_unref_f{};
    av_opt_set_func av_opt_set_f{};
    av_opt_set_int_func av_opt_set_int_f{};
    av_strerror_func av_strerror_f{};
    av_log_set_level_func av_log_set_level_f{};
    av_log_set_callback_func av_log_set_callback_f{};

    // libavcodec
    static inline avcodec_version_func avcodec_version_f{};
    static inline avcodec_configuration_func avcodec_configuration_f{};
    static inline avcodec_free_context_func avcodec_free_context_f{};
    static inline av_packet_free_func av_packet_free_f{};
    avcodec_find_encoder_by_name_func avcodec_find_encoder_by_name_f{};
    avcodec_alloc_context3_func avcodec_alloc_context3_f{};
    avcodec_open2_func avcodec_open2_f{};
    av_packet_alloc_func av_packet_alloc_f{};
    avcodec_send_frame_func avcodec_send_frame_f{};
    avcodec_receive_packet_func avcodec_receive_packet_f{};
    av_packet_unref_func av_packet_unref_f{};

    DlHandlerGuard libavutil{};
    DlHandlerGuard libavcodec{};

    FFmpeg();
    ~FFmpeg() = default;

    static void av_log_callback(void *ptr, int level, const char *fmt, va_list vl);

    bool available{};
    std::string load_error;

public:
    [[nodiscard]] static FFmpeg &get() {
        static FFmpeg instance;
        return instance;
    }

    [[nodiscard]] bool is_available() const {
        return available;
    }

    // Why libavcodec or libavutil did not load (empty when available).
    [[nodiscard]] const std::string &get_load_error() const {
        return load_error;
    }

    [[nodiscard]] unsigned avcodec_version() const {
        return avcodec_version_f();
    }

    // libavutil
    static void av_frame_free(AVFrame **frame) {
        av_frame_free_f(frame);
    }

    [[nodiscard]] AVFrame *av_frame_alloc() const {
        return av_frame_alloc_f();
    }

    [[nodiscard]] int av_frame_get_buffer(AVFrame *frame, int align) const {
        return av_frame_get_buffer_f(frame, align);
    }

    void av_frame_unref(AVFrame *frame) const {
        av_frame_unref_f(frame);
    }

    [[nodiscard]] int av_opt_set(void *obj, const char *name, const char *val, int search_flags) const {
        return av_opt_set_f(obj, name, val, search_flags);
    }

    [[nodiscard]] int av_opt_set_int(void *obj, const char *name, int64_t val, int search_flags) const {
        return av_opt_set_int_f(obj, name, val, search_flags);
    }

    // libavcodec
    static void avcodec_free_context(AVCodecContext **avctx) {
        avcodec_free_context_f(avctx);
    }

    static void av_packet_free(AVPacket **pkt) {
        av_packet_free_f(pkt);
    }

    [[nodiscard]] AVCodecContext *avcodec_alloc_context3(const AVCodec *codec) const {
        return avcodec_alloc_context3_f(codec);
    }

    [[nodiscard]] int avcodec_open2(AVCodecContext *avctx, const AVCodec *codec, AVDictionary **options) const {
        return avcodec_open2_f(avctx, codec, options);
    }

    [[nodiscard]] const AVCodec *avcodec_find_encoder_by_name(const char *name) const {
        return avcodec_find_encoder_by_name_f(name);
    }

    [[nodiscard]] AVPacket *av_packet_alloc() const {
        return av_packet_alloc_f();
    }

    int avcodec_send_frame(AVCodecContext *avctx, const AVFrame *frame) const {
        return avcodec_send_frame_f(avctx, frame);
    }

    [[nodiscard]] int avcodec_receive_packet(AVCodecContext *avctx, AVPacket *avpkt) const {
        return avcodec_receive_packet_f(avctx, avpkt);
    }

    void av_packet_unref(AVPacket *pkt) const {
        av_packet_unref_f(pkt);
    }

    DEFINE_GUARD(Frame, AVFrame)
    DEFINE_GUARD(Packet, AVPacket)
    DEFINE_GUARD(Context, AVCodecContext)

    [[nodiscard]] std::string get_error_description(int err) const {
        char errbuf[AV_ERROR_MAX_STRING_SIZE]{};
        av_strerror_f(err, errbuf, AV_ERROR_MAX_STRING_SIZE);

        return {errbuf};
    }
};
