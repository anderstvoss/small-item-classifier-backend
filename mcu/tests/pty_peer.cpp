// POSIX MCU peer that uses the same C++ client against a real Pi Python process
// on a pseudo-terminal master. Used only in Linux CI; no motor code.
#include <ClassifierLink.h>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <fcntl.h>
#include <iostream>
#include <unistd.h>
#include <chrono>
#include <thread>

class FdUart final : public sic::ByteStream {
 public:
  explicit FdUart(int fd) : fd_(fd) {}
  int available() override {
    // Nonblocking read, one byte cached in a small FIFO.
    if (used_ < len_) return static_cast<int>(len_ - used_);
    const ssize_t n = ::read(fd_, buf_, sizeof(buf_));
    if (n > 0) { used_ = 0; len_ = static_cast<size_t>(n); }
    return (n > 0) ? static_cast<int>(n) : 0;
  }
  int readByte() override {
    if (used_ >= len_) return -1;
    return static_cast<unsigned char>(buf_[used_++]);
  }
  bool writeBytes(const uint8_t* bytes, size_t n) override {
    size_t sent = 0;
    while (sent < n) {
      const ssize_t result = ::write(fd_, bytes + sent, n - sent);
      if (result < 0 && errno == EINTR) continue;
      if (result <= 0) return false;
      sent += static_cast<size_t>(result);
    }
    return true;
  }
 private:
  int fd_;
  char buf_[1024] = {};
  size_t used_ = 0, len_ = 0;
};
int main(int argc, char** argv) {
  if (argc != 2) return 2;
  const int fd = std::atoi(argv[1]); // inherited PTY master file descriptor
  if (fd < 0) return 2;
  const int flags = ::fcntl(fd, F_GETFL);
  if (flags < 0 || ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) return 2;
  FdUart uart(fd);
  sic::Client client(uart);
  bool sent = false;
  const auto start = std::chrono::steady_clock::now();
  while (true) {
    const auto now = std::chrono::steady_clock::now();
    auto t = std::chrono::duration_cast<std::chrono::milliseconds>(now-start).count();
    if (t > 7000) { std::cerr << "MCU timeout\n"; return 1; }
    client.setBootOk(true, static_cast<uint32_t>(t));
    client.poll(static_cast<uint32_t>(t));
    if (client.ready() && !sent) {
      if (!client.requestClassification(static_cast<uint32_t>(t), 1500)) return 3;
      sent = true;
    }
    sic::Result result;
    if (client.takeResult(result)) {
      if (result.classId != 1) {
        std::cerr << "Wrong classification: " << result.classId << "\n";
        return 4;
      }
      std::cout << "PASS: real Pi Python replay to native simulated MCU UART "
                   "seq=" << result.sequence << " class=" << result.classId << "\n";
      return 0;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(2));
  }
}
