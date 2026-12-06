// C++ checks for AvatarAnimationController.hpp and SkeletalState.hpp.
// Build: g++ -std=c++17 -Wall -Wextra -Werror -I.. test_handoff.cpp -o test_handoff && ./test_handoff
#include "AvatarAnimationController.hpp"
#include "SkeletalState.hpp"
#include <cstdio>
static int fails = 0;
#define CHECK(c) do { if (!(c)) { std::printf("FAIL line %d: %s\n", __LINE__, #c); ++fails; } } while (0)
static float maxDiff(const glm::mat4& a, const glm::mat4& b) { float m = 0; for (int c = 0; c < 4; ++c) for (int r = 0; r < 4; ++r) m = std::fmax(m, std::fabs(a[c][r] - b[c][r])); return m; }
int main() {
    AvatarAnimationController ac(42);
    for (int i = 0; i < 30; ++i) ac.update(1.f/60, "M", 0.5f);
    CHECK(ac.currentWeights[ARKit::mouthClose] > 0.11f); CHECK(std::fabs(ac.currentWeights[ARKit::mouthClose] - ac.currentWeights[ARKit::jawOpen]) < 1e-4f);
    for (int i = 0; i < 30; ++i) ac.update(1.f/60, "AA", 0.5f);
    CHECK(ac.currentWeights[ARKit::mouthClose] < 0.01f);
    CHECK(ac.currentWeights[ARKit::jawOpen] > 0.65f);
    for (int i = 0; i < 30; ++i) ac.update(1.f/60, "M", 0.5f);
    for (int i = 0; i < 30; ++i) ac.update(1.f/60, "", 0.0f);
    CHECK(ac.currentWeights[ARKit::mouthClose] < 0.01f);
    AvatarAnimationController bc(7); float peak = 0; int blinks = 0; bool closed = false;
    for (int i = 0; i < 600; ++i) { bc.update(1.f/60, "", 0); float w = bc.currentWeights[ARKit::eyeBlinkLeft]; peak = std::fmax(peak, w); if (w > 0.5f && !closed) { closed = true; ++blinks; } if (w < 0.1f) closed = false; }
    CHECK(peak > 0.8f); CHECK(blinks >= 2);
    CHECK(ARKit::indexOf("tongueOut") == 51); CHECK(ARKit::indexOf("jawOpen") == ARKit::jawOpen); CHECK(ARKit::indexOf("bogus") == -1);
    auto remap = buildTargetRemap({"mouthClose", "notAShape", "jawOpen"});
    float gpu[kMaxGpuMorphTargets]; for (float& g : gpu) g = -1;
    ac.packGpuWeights(remap, gpu);
    CHECK(gpu[0] == ac.currentWeights[ARKit::mouthClose]); CHECK(gpu[1] == 0.f); CHECK(gpu[2] == ac.currentWeights[ARKit::jawOpen]); CHECK(gpu[63] == 0.f);
    SkeletalState s; s.idleScale = 0;
    s.evaluateHeadPose(0, 0, 0, 0);
    for (int j = 0; j < SkeletalState::kMaxJoints; ++j) CHECK(maxDiff(s.jointMatrices[j], glm::mat4(1)) < 1e-5f);
    s.evaluateHeadPose(0, 0.5f, 0, 0);
    glm::vec4 neckPivot(0, 0.35f, 0, 1), face(0, 0.70f, 0.10f, 1);
    CHECK(glm::length(glm::vec3(s.jointMatrices[1] * neckPivot - neckPivot)) < 1e-5f);
    CHECK(glm::length(glm::vec3(s.jointMatrices[2] * face - face)) > 0.01f);
    CHECK(maxDiff(s.jointMatrices[0], glm::mat4(1)) < 1e-5f);
    s.model = glm::translate(glm::mat4(1), glm::vec3(1, 2, 3)); s.evaluateHeadPose(0, 0, 0, 0);
    CHECK(maxDiff(s.jointMatrices[2], s.model) < 1e-5f);
    std::printf(fails ? "%d FAILED\n" : "all checks passed\n", fails);
    return fails != 0;
}
