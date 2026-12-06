#pragma once
// Fixed version of the Meshy handoff head/neck pose code. Changes are listed in README.md.
//
// Produces the final skinning matrices the vertex shader expects (SkeletonUBO.joints[8]):
//
//     jointMatrices[j] = model * globalJointTransform[j] * inverseBindMatrix[j]
//
// The original returned raw joint transforms with no inverse bind matrix, which moves every
// skinned vertex by the bone's rest offset (the mesh jumps away from its bind pose).
//
// Joint chain (fixed): 0 Chest_Anchor -> 1 Neck -> 2 Head.

#include <array>
#include <cmath>
#include <glm/glm.hpp>
#include <glm/gtc/matrix_transform.hpp>
#include <glm/gtc/quaternion.hpp>

struct SkeletalState {
   static constexpr int kJointCount = 3;   // Chest_Anchor, Neck, Head
   static constexpr int kMaxJoints  = 8;   // matches SkeletonUBO.joints[8] in avatar.vert

   // Upload all 8 to SkeletonUBO; unused slots stay identity.
   std::array<glm::mat4, kMaxJoints> jointMatrices;

   // Rest (bind) pose: each joint's local transform relative to its parent, and the glTF
   // inverse bind matrices. Load both from the rigged GLB's skin (node.matrix or TRS, and
   // skin.inverseBindMatrices). The defaults are placeholders for a bust whose origin sits
   // between the collar bones, and their inverse binds are derived from them.
   std::array<glm::mat4, kJointCount> localRest;
   std::array<glm::mat4, kJointCount> inverseBind;

   // Object-to-world transform of the armature (the skinned mesh's placement in the scene).
   glm::mat4 model{1.0f};

   // Share of the head rotation taken by the Neck joint; Head takes the rest.
   // 0.4 / 0.6 as written in the handoff's section 3.2.
   float neckShare = 0.4f;

   // Scales the procedural idle drift; 0 disables it (useful for testing the bind pose).
   float idleScale = 1.0f;

   SkeletalState() {
       jointMatrices.fill(glm::mat4(1.0f));
       localRest = {
           glm::mat4(1.0f),                                                   // Chest_Anchor
           glm::translate(glm::mat4(1.0f), glm::vec3(0.0f, 0.35f, 0.0f)),     // Neck
           glm::translate(glm::mat4(1.0f), glm::vec3(0.0f, 0.25f, 0.0f)),     // Head
       };
       deriveInverseBindFromRest();
   }

   // Use when the rest pose is the bind pose and the GLB gives no inverse bind matrices.
   void deriveInverseBindFromRest() {
       glm::mat4 global(1.0f);
       for (int j = 0; j < kJointCount; ++j) {
           global = global * localRest[j];
           inverseBind[j] = glm::inverse(global);
       }
   }

   // Pitch (nod), yaw (turn) and roll (tilt) in radians, applied about each joint's local axes.
   void evaluateHeadPose(float timeSeconds, float targetPitch, float targetYaw, float targetRoll) {
       // 1. Procedural micro-tremor / natural breathing drift
       const float idlePitch = std::sin(timeSeconds * 1.2f) * 0.02f  * idleScale;
       const float idleRoll  = std::cos(timeSeconds * 0.7f) * 0.015f * idleScale;
       const float idleYaw   = std::sin(timeSeconds * 0.5f) * 0.025f * idleScale;

       const glm::vec3 total(targetPitch + idlePitch, targetYaw + idleYaw, targetRoll + idleRoll);
       const float headShare = 1.0f - neckShare;

       // 2. Chest (root) stays at its rest pose
       const glm::mat4 chestGlobal = localRest[0];

       // 3. Neck: rest offset from chest, then its share of the rotation
       const glm::mat4 neckGlobal = chestGlobal * localRest[1] *
                                    glm::mat4_cast(glm::quat(total * neckShare));

       // 4. Head: rest offset from neck, then the remaining rotation
       const glm::mat4 headGlobal = neckGlobal * localRest[2] *
                                    glm::mat4_cast(glm::quat(total * headShare));

       // 5. Final skinning matrices
       jointMatrices[0] = model * chestGlobal * inverseBind[0];
       jointMatrices[1] = model * neckGlobal  * inverseBind[1];
       jointMatrices[2] = model * headGlobal  * inverseBind[2];
   }
};
