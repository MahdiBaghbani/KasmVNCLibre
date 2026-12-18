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

#include "ffmpeg.h"
#include <stdexcept>
#include "LogWriter.h"

static rfb::LogWriter vlog("ffmpeg");

FFmpeg::FFmpeg() {
    using namespace std::string_literals;

    // The exact sonames of the headers this was built against: a library of another ABI never loads.
    auto load_lib = [](const char *soname) {
        void *handle = dlopen(soname, RTLD_NOW);
        if (!handle) {
            const char *err = dlerror();
            throw std::runtime_error("Could not open "s + soname + ": " + (err ? err : "unknown error"));
        }

        return DlHandlerGuard{handle};
    };

    try {
        // libavutil
        libavutil = load_lib("libavutil.so." AV_STRINGIFY(LIBAVUTIL_VERSION_MAJOR));
        auto handle = libavutil.get();

        av_frame_free_f = D_LOOKUP_SYM(handle, av_frame_free);
        av_frame_alloc_f = D_LOOKUP_SYM(handle, av_frame_alloc);
        av_frame_unref_f = D_LOOKUP_SYM(handle, av_frame_unref);
        av_frame_get_buffer_f = D_LOOKUP_SYM(handle, av_frame_get_buffer);
        av_opt_set_f = D_LOOKUP_SYM(handle, av_opt_set);
        av_opt_set_int_f = D_LOOKUP_SYM(handle, av_opt_set_int);
        av_strerror_f = D_LOOKUP_SYM(handle, av_strerror);
        av_log_set_level_f = D_LOOKUP_SYM(handle, av_log_set_level);
        av_log_set_callback_f = D_LOOKUP_SYM(handle, av_log_set_callback);

        vlog.debug("libavutil.so loaded");

        // libavcodec
        libavcodec = load_lib("libavcodec.so." AV_STRINGIFY(LIBAVCODEC_VERSION_MAJOR));
        handle = libavcodec.get();

        avcodec_version_f = D_LOOKUP_SYM(handle, avcodec_version);
        avcodec_configuration_f = D_LOOKUP_SYM(handle, avcodec_configuration);
        avcodec_free_context_f = D_LOOKUP_SYM(handle, avcodec_free_context);
        avcodec_open2_f = D_LOOKUP_SYM(handle, avcodec_open2);
        avcodec_find_encoder_by_name_f = D_LOOKUP_SYM(handle, avcodec_find_encoder_by_name);
        avcodec_alloc_context3_f = D_LOOKUP_SYM(handle, avcodec_alloc_context3);
        avcodec_send_frame_f = D_LOOKUP_SYM(handle, avcodec_send_frame);
        avcodec_receive_packet_f = D_LOOKUP_SYM(handle, avcodec_receive_packet);
        av_packet_unref_f = D_LOOKUP_SYM(handle, av_packet_unref);
        av_packet_alloc_f = D_LOOKUP_SYM(handle, av_packet_alloc);
        av_packet_free_f = D_LOOKUP_SYM(handle, av_packet_free);
        vlog.debug("libavcodec.so loaded");

        av_log_set_level_f(AV_LOG_VERBOSE); // control what is emitted
        av_log_set_callback_f(av_log_callback);

        const auto ver = avcodec_version_f();
        vlog.debug("libavcodec version: %d.%d.%d", AV_VERSION_MAJOR(ver), AV_VERSION_MINOR(ver), AV_VERSION_MICRO(ver));

        const auto *config = avcodec_configuration_f();
        vlog.debug("libavcodec configuration: %s", config);

        available = true;
    } catch (std::exception &e) {
        load_error = e.what();
        vlog.error("%s", e.what());

        return;
    }
}

void FFmpeg::av_log_callback(void *ptr, int level, const char *fmt, va_list vl) {
    if (level > AV_LOG_VERBOSE)
        return;

    char buffer[1024];
    vsnprintf(buffer, sizeof(buffer), fmt, vl);
    if (level <= AV_LOG_ERROR)
        vlog.error("[FFmpeg] %s", buffer);
    else
        vlog.debug("[FFmpeg Debug] %s", buffer);
}
