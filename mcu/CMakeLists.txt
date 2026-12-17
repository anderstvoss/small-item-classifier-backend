cmake_minimum_required(VERSION 3.20)
project(sic_mcu_simulation LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
include(FetchContent)
FetchContent_Declare(
  arduinojson
  GIT_REPOSITORY https://github.com/bblanchon/ArduinoJson.git
  GIT_TAG v7.4.3
  GIT_SHALLOW TRUE
)
FetchContent_MakeAvailable(arduinojson)
add_library(classifier_link STATIC lib/ClassifierLink/src/ClassifierLink.cpp)
target_include_directories(classifier_link PUBLIC lib/ClassifierLink/src)
target_link_libraries(classifier_link PUBLIC ArduinoJson)
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
  target_compile_options(classifier_link PRIVATE -Wall -Wextra -Wpedantic -Werror=multichar)
endif()
enable_testing()
add_executable(uart_hardware_sim tests/hardware_sim.cpp)
target_link_libraries(uart_hardware_sim PRIVATE classifier_link)
add_test(NAME uart_hardware_sim COMMAND uart_hardware_sim)
add_executable(pi_mcu_peer tests/pty_peer.cpp)
target_link_libraries(pi_mcu_peer PRIVATE classifier_link)

add_executable(pi_power_gpio_sim tests/test_power.cpp)
target_link_libraries(pi_power_gpio_sim PRIVATE classifier_link)
add_test(NAME pi_power_gpio_sim COMMAND pi_power_gpio_sim)
