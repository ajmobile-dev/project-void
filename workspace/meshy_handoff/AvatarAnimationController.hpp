#pragma once
// Fixed version of the Meshy handoff TTS / blink controller. Changes are listed in README.md.
//
// Weights are kept in canonical ARKit order (ARKit::Index). The GLB's morph targets can be in any
// order, so build a remap from the GLB's target names (glTF: mesh.extras.targetNames) once at load
// time with buildTargetRemap(), then call packGpuWeights() each frame to fill the MorphUBO.

#include <array>
#include <cstdint>
#include <random>
#include <string>
#include <string_view>
#include <vector>
#include <algorithm>
#include <cmath>

namespace ARKit {
   // The 52 ARKit blend shapes, in Apple's ARFaceAnchor.BlendShapeLocation order.
   enum Index : int {
       eyeBlinkLeft, eyeLookDownLeft, eyeLookInLeft, eyeLookOutLeft, eyeLookUpLeft,
       eyeSquintLeft, eyeWideLeft,
       eyeBlinkRight, eyeLookDownRight, eyeLookInRight, eyeLookOutRight, eyeLookUpRight,
       eyeSquintRight, eyeWideRight,
       jawForward, jawLeft, jawRight, jawOpen,
       mouthClose, mouthFunnel, mouthPucker, mouthLeft, mouthRight,
       mouthSmileLeft, mouthSmileRight, mouthFrownLeft, mouthFrownRight,
       mouthDimpleLeft, mouthDimpleRight, mouthStretchLeft, mouthStretchRight,
       mouthRollLower, mouthRollUpper, mouthShrugLower, mouthShrugUpper,
       mouthPressLeft, mouthPressRight, mouthLowerDownLeft, mouthLowerDownRight,
       mouthUpperUpLeft, mouthUpperUpRight,
       browDownLeft, browDownRight, browInnerUp, browOuterUpLeft, browOuterUpRight,
       cheekPuff, cheekSquintLeft, cheekSquintRight,
       noseSneerLeft, noseSneerRight,
       tongueOut,
       Count
   };
   static_assert(Count == 52, "ARKit defines exactly 52 blend shapes");

   inline constexpr std::array<std::string_view, Count> Names = {
       "eyeBlinkLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft",
       "eyeSquintLeft", "eyeWideLeft",
       "eyeBlinkRight", "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight", "eyeLookUpRight",
       "eyeSquintRight", "eyeWideRight",
       "jawForward", "jawLeft", "jawRight", "jawOpen",
       "mouthClose", "mouthFunnel", "mouthPucker", "mouthLeft", "mouthRight",
       "mouthSmileLeft", "mouthSmileRight", "mouthFrownLeft", "mouthFrownRight",
       "mouthDimpleLeft", "mouthDimpleRight", "mouthStretchLeft", "mouthStretchRight",
       "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
       "mouthPressLeft", "mouthPressRight", "mouthLowerDownLeft", "mouthLowerDownRight",
       "mouthUpperUpLeft", "mouthUpperUpRight",
       "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
       "cheekPuff", "cheekSquintLeft", "cheekSquintRight",
       "noseSneerLeft", "noseSneerRight",
       "tongueOut",
   };

   // Returns the ARKit index for a shape name, or -1. Case-sensitive, as exported by ARKit tools.
   inline int indexOf(std::string_view name) {
       for (int i = 0; i < Count; ++i)
           if (Names[i] == name) return i;
       return -1;
   }
}

// GPU side holds up to 64 morph weights (MorphUBO.weights is vec4[16]).
inline constexpr std::size_t kMaxGpuMorphTargets = 64;

// remap[glbSlot] = ARKit index driving that GLB morph target, or -1 if the name is not an ARKit shape.
inline std::vector<int> buildTargetRemap(const std::vector<std::string>& glbTargetNames) {
   std::vector<int> remap;
   remap.reserve(glbTargetNames.size());
   for (const auto& name : glbTargetNames) remap.push_back(ARKit::indexOf(name));
   return remap;
}

class AvatarAnimationController {
public:
   std::array<float, ARKit::Count> currentWeights{};
   std::array<float, ARKit::Count> targetWeights{};

   float blinkTimer = 0.0f;
   float blinkInterval = 3.5f;

   explicit AvatarAnimationController(std::uint32_t seed = std::random_device{}())
       : rng_(seed) {}

   void update(float deltaTime, const std::string& phoneme, float volume) {
       processSpeechViseme(phoneme, volume);
       processProceduralBlink(deltaTime);

       // Exponential smoothing (damping) for organic transitions
       const float blendSpeed = 22.0f;
       const float t = std::clamp(deltaTime * blendSpeed, 0.0f, 1.0f);
       for (std::size_t i = 0; i < ARKit::Count; ++i) {
           currentWeights[i] += (targetWeights[i] - currentWeights[i]) * t;
       }
   }

   // Fills the 64 GPU slots (MorphUBO.weights, 4 per vec4) in the GLB's morph target order.
   // Slots with no ARKit mapping, and slots past remap.size(), are set to 0.
   void packGpuWeights(const std::vector<int>& remap, float out[kMaxGpuMorphTargets]) const {
       for (std::size_t slot = 0; slot < kMaxGpuMorphTargets; ++slot) {
           const int arkit = slot < remap.size() ? remap[slot] : -1;
           out[slot] = arkit >= 0 ? currentWeights[static_cast<std::size_t>(arkit)] : 0.0f;
       }
   }

private:
   static constexpr float kLipPressJaw = 0.12f;
   std::mt19937 rng_;

   void processSpeechViseme(const std::string& p, float vol) {
       // Reset every viseme target this function can set, so none of them sticks
       // (the original never reset mouthClose, leaving the lips shut after M/B/P).
       targetWeights[ARKit::jawOpen]     = 0.0f;
       targetWeights[ARKit::mouthClose]  = 0.0f;
       targetWeights[ARKit::mouthFunnel] = 0.0f;
       targetWeights[ARKit::mouthPucker] = 0.0f;

       if (vol < 0.02f) return;

       // Phoneme mapping standard
       if (p == "AA" || p == "AH") {
           targetWeights[ARKit::jawOpen] = std::clamp(vol * 1.4f, 0.0f, 1.0f);
       } else if (p == "OH" || p == "AO") {
           targetWeights[ARKit::jawOpen]     = std::clamp(vol * 0.8f, 0.0f, 0.7f);
           targetWeights[ARKit::mouthFunnel] = 0.75f;
       } else if (p == "UW" || p == "OW") {
           targetWeights[ARKit::mouthPucker] = 0.9f;
           targetWeights[ARKit::jawOpen]     = 0.2f;
       } else if (p == "M" || p == "B" || p == "P") {
           // ARKit mouthClose means "lips together while the jaw is open": it cancels jawOpen's
           // lip movement, so it must never exceed jawOpen (alone it pushes the lower lip up through
           // the upper lip). Pressed lips = jaw slightly dropped, lips held shut.
           targetWeights[ARKit::jawOpen]     = kLipPressJaw;
           targetWeights[ARKit::mouthClose]  = kLipPressJaw;
       }
   }

   void processProceduralBlink(float deltaTime) {
       blinkTimer += deltaTime;
       if (blinkTimer >= blinkInterval) {
           targetWeights[ARKit::eyeBlinkLeft]  = 1.0f;
           targetWeights[ARKit::eyeBlinkRight] = 1.0f;

           if (blinkTimer >= blinkInterval + 0.12f) { // Blink duration: 120ms
               targetWeights[ARKit::eyeBlinkLeft]  = 0.0f;
               targetWeights[ARKit::eyeBlinkRight] = 0.0f;
               blinkTimer = 0.0f;
               // Natural variation: next blink in 2.5 .. 4.5 s
               blinkInterval = std::uniform_real_distribution<float>(2.5f, 4.5f)(rng_);
           }
       }
   }
};
