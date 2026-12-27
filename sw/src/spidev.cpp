// SPDX-License-Identifier: MIT
#include "openring25/spidev.hpp"

#include <fcntl.h>
#include <linux/spi/spidev.h>
#include <sys/ioctl.h>
#include <unistd.h>

#include <array>
#include <cerrno>

namespace openring25 {

bool Spidev::open(const char* path, std::uint32_t hz) {
    close();
    file_ = ::open(path, O_RDWR | O_CLOEXEC);
    if (file_ < 0) return false;
    hz_ = hz;
    std::uint8_t mode = SPI_MODE_0, bits = 8;
    if (::ioctl(file_, SPI_IOC_WR_MODE, &mode) >= 0 && ::ioctl(file_, SPI_IOC_WR_BITS_PER_WORD, &bits) >= 0 &&
        ::ioctl(file_, SPI_IOC_WR_MAX_SPEED_HZ, &hz_) >= 0) {
        return true;
    }
    const int reason = errno;
    close();
    errno = reason;
    return false;
}

void Spidev::close() {
    if (file_ >= 0) ::close(file_);
    file_ = -1;
}

bool Spidev::transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) {
    // Both parts in one message, so that chip select stays low. Without tx_buf the kernel sends 0.
    std::array<spi_ioc_transfer, 2> parts{};
    parts[0].tx_buf = reinterpret_cast<std::uintptr_t>(out.data());
    parts[0].len = static_cast<std::uint32_t>(out.size());
    parts[1].rx_buf = reinterpret_cast<std::uintptr_t>(in.data());
    parts[1].len = static_cast<std::uint32_t>(in.size());
    for (spi_ioc_transfer& part : parts) part.speed_hz = hz_;
    const int sent = in.empty() ? ::ioctl(file_, SPI_IOC_MESSAGE(1), parts.data())
                                : ::ioctl(file_, SPI_IOC_MESSAGE(2), parts.data());
    return sent == static_cast<int>(out.size() + in.size());
}

}  // namespace openring25
