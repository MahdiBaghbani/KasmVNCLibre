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
#pragma once

#include <array>
#include "rdr/types.h"

namespace rfb {
    // The H.264 stream's quality scale (CRF) and the presets offered to viewers.
    struct EncoderConfiguration {
        struct Range {
            rdr::S32 min{};
            rdr::S32 max{};
        };

        Range quality{};
        Range allowed_quality{};
        std::array<rdr::S32, 5> presets{};
        // AV_PROFILE_H264_CONSTRAINED_BASELINE
        rdr::S32 profile{};
    };

    inline constexpr EncoderConfiguration h264_configuration{{0, 51}, {0, 50}, {9, 18, 25, 39, 50}, 66 | 1 << 9};
} // namespace rfb
