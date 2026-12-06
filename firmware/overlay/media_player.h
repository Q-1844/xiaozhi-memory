#pragma once

namespace LocalMedia {

void RegisterTools();
bool Busy();
bool AudioRequested();
void Interrupt();
void LeavingIdle();
void Tick();

} // namespace LocalMedia
