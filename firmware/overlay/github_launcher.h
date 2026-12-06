#pragma once
#include <string>

// Run Init once at board/application tool initialization.
// The two MCP handlers do not perform network I/O on the caller's task.
namespace GitHubLauncher {
bool Init();
std::string RequestStart();
std::string RequestStatus();
}
