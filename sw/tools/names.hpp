// SPDX-License-Identifier: MIT
// Texts that the programs show for the values of the driver.
#pragma once

#include "openring25/node.hpp"

namespace openring25::tools {

const char* explain(Error error);
const char* name(Role role);
const char* name(Rate rate);  // in kHz

}  // namespace openring25::tools
