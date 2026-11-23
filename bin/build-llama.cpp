#!/bin/bash


git clone https://github.com/ggml-org/llama.cpp.git && \
cd llama.cpp && \
cmake -B build && \
cmake --build build --config Release -j$(nproc) && \
./build/bin/llama-cli --version



#./build/bin/llama-cli -m path/to/your/model.gguf -p "Why is the sky blue?" -n 128

##CUDA AMD
#cmake -B build -DGGML_CUDA=ON
#cmake --build build --config Release -j$(nproc)

##macOS uses the Metal framework natively. No external drivers are needed
#cmake -B build -DGGML_METAL=ON
#cmake --build build --config Release -j$(nproc)

##AMD ROCm Software platform
#cmake -B build -DGGML_HIP=ON
#cmake --build build --config Release -j$(nproc)
