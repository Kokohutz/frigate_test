# syntax=docker/dockerfile:1.6

# https://askubuntu.com/questions/972516/debian-frontend-environment-variable
ARG DEBIAN_FRONTEND=noninteractive

# Globally set pip break-system-packages option to avoid having to specify it every time
ARG PIP_BREAK_SYSTEM_PACKAGES=1

ARG BASE_IMAGE=debian:12
ARG SLIM_BASE=debian:12-slim

# A hook that allows us to inject commands right after the base images
ARG BASE_HOOK=

FROM ${BASE_IMAGE} AS base
ARG PIP_BREAK_SYSTEM_PACKAGES
ARG BASE_HOOK

RUN sh -c "$BASE_HOOK"

FROM --platform=${BUILDPLATFORM} debian:12 AS base_host
ARG PIP_BREAK_SYSTEM_PACKAGES

FROM ${SLIM_BASE} AS slim-base
ARG PIP_BREAK_SYSTEM_PACKAGES
ARG BASE_HOOK

RUN sh -c "$BASE_HOOK"

FROM slim-base AS wget
ARG DEBIAN_FRONTEND
RUN apt-get update \
    && apt-get install -y wget xz-utils \
    && rm -rf /var/lib/apt/lists/*
# GitHub turns down a download now and then, so don't give up at once
RUN echo "retry_on_http_error = 429,500,502,503,504" >> /etc/wgetrc
WORKDIR /rootfs

FROM base AS nginx
ARG DEBIAN_FRONTEND
ENV CCACHE_DIR /root/.ccache
ENV CCACHE_MAXSIZE 2G

RUN --mount=type=bind,source=docker/main/build_nginx.sh,target=/deps/build_nginx.sh \
    /deps/build_nginx.sh

FROM wget AS sqlite-vec
ARG DEBIAN_FRONTEND

# Build sqlite_vec from source
COPY docker/main/build_sqlite_vec.sh /deps/build_sqlite_vec.sh
RUN --mount=type=tmpfs,target=/tmp --mount=type=tmpfs,target=/var/cache/apt \
    --mount=type=bind,source=docker/main/build_sqlite_vec.sh,target=/deps/build_sqlite_vec.sh \
    --mount=type=cache,target=/root/.ccache \
    /deps/build_sqlite_vec.sh

# Build intel-media-driver from source against bookworm's system libva so it
# works with Debian 12's glibc/libstdc++ (pre-built noble/trixie packages
# require glibc 2.38 which is not available on bookworm).
FROM base AS intel-media-driver
ARG DEBIAN_FRONTEND
RUN --mount=type=bind,source=docker/main/build_intel_media_driver.sh,target=/deps/build_intel_media_driver.sh \
    /deps/build_intel_media_driver.sh

FROM wget AS go2rtc
ARG TARGETARCH
RUN --mount=type=bind,source=docker/main/install_go2rtc.sh,target=/deps/install_go2rtc.sh \
    /deps/install_go2rtc.sh

FROM wget AS tempio
ARG TARGETARCH
RUN --mount=type=bind,source=docker/main/install_tempio.sh,target=/deps/install_tempio.sh \
    /deps/install_tempio.sh

####
#
# OpenVino Support
#
# 1. Download and convert a model from Intel's Public Open Model Zoo
#
####
# Download and Convert OpenVino model
FROM base_host AS ov-converter
ARG DEBIAN_FRONTEND

# Install OpenVINO for model conversion
COPY docker/main/requirements-ov.txt /requirements-ov.txt
RUN apt-get -qq update \
    && apt-get -qq install -y wget curl python3 python3-distutils \
    && echo "retry_on_http_error = 429,500,502,503,504" >> /etc/wgetrc \
    && wget -q https://bootstrap.pypa.io/get-pip.py -O get-pip.py \
    && sed -i 's/args.append("setuptools")/args.append("setuptools==77.0.3")/' get-pip.py \
    && python3 get-pip.py "pip" \
    && pip3 install -r /requirements-ov.txt

# Get OpenVino Model
RUN --mount=type=bind,source=docker/main/build_ov_model.py,target=/build_ov_model.py \
    mkdir /models && cd /models \
    && wget http://download.tensorflow.org/models/object_detection/ssdlite_mobilenet_v2_coco_2018_05_09.tar.gz \
    && tar -xvf ssdlite_mobilenet_v2_coco_2018_05_09.tar.gz \
    && python3 /build_ov_model.py

####
#
# Default CPU model
#
# Besides the published model, a version of it that accepts any input size is
# made for the CPU saver
#
####
FROM ov-converter AS cpu-model-converter

RUN pip3 install ai-edge-litert==2.5.0

RUN --mount=type=bind,source=docker/main/build_cpu_model.py,target=/build_cpu_model.py \
    cd /models \
    && wget -qO cpu_model.tflite https://github.com/google-coral/test_data/raw/release-frogfish/ssdlite_mobiledet_coco_qat_postprocess.tflite \
    && python3 /build_cpu_model.py cpu_model.tflite cpu_model_elastic.tflite

####
#
# Models for browsers
#
# Devices that show a live view can detect objects themselves: with one of the
# versions of D-FINE (https://github.com/Peterande/D-FINE, Apache-2.0) if they have a
# GPU, otherwise with the elastic CPU model
#
####
FROM ov-converter AS browser-model-exporter

RUN pip3 install --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple torch==2.16.0 \
    && pip3 install onnx==1.24.0

RUN --mount=type=bind,source=docker/main/export_dfine.py,target=/export_dfine.py \
    mkdir -p /dfine/source /dfine/weights && cd /dfine/weights \
    && WEIGHTS=https://github.com/Peterande/storage/releases/download/dfinev1.0 \
    && wget -q "$WEIGHTS/dfine_n_coco.pth" "$WEIGHTS/dfine_s_obj2coco.pth" "$WEIGHTS/dfine_m_obj2coco.pth" \
    && echo "41973938d2784d38a9836990d805b8392855ebf611aba55f0f7add90e110744c  dfine_n_coco.pth" | sha256sum -c - \
    && echo "75bedc333cdf665f9cddd2c6a2a9baa34e0e5e9a38db7bb8e6110edc3b4ba8eb  dfine_s_obj2coco.pth" | sha256sum -c - \
    && echo "183caeb10b3266b62b9bc36917f8b7c0b10c14d3ed2dc4c9ce776ea14e3ec1d8  dfine_m_obj2coco.pth" | sha256sum -c - \
    && wget -qO - https://github.com/Peterande/D-FINE/archive/c09540b2475cc6eff45b1e1322bbb28eea19bb26.tar.gz | tar xz --strip-components=1 -C /dfine/source \
    && python3 /export_dfine.py /dfine/source /dfine/weights /dfine/models

RUN pip3 install transformers==5.27.1 onnxruntime==1.32.0

RUN --mount=type=bind,source=docker/main/export_plate_finder.py,target=/export_plate_finder.py \
    mkdir -p /plates/source && cd /plates/source \
    && FINDER=https://huggingface.co/tinylens/license-plate-detector-small/resolve/1b6f82f3be16c1fa1214576807721202275357e7 \
    && wget -q "$FINDER/config.json" "$FINDER/model.safetensors" \
    && echo "f5d8672fa98c14a909242db08551cc52f75761a0828d0d979dd7b8966ddd9937  config.json" | sha256sum -c - \
    && echo "2aa86ede8721297199c4fb0ea1b4d3f462df6a2dc98096cd8af6096d75da5a8f  model.safetensors" | sha256sum -c - \
    && python3 /export_plate_finder.py /plates/source /plates/finder.onnx

FROM cpu-model-converter AS browser-model-converter

RUN pip3 install onnx==1.24.0 onnxruntime==1.32.0 pillow==13.0.0

RUN --mount=type=bind,source=docker/main/build_browser_models.py,target=/build_browser_models.py \
    --mount=type=bind,source=docker/rockchip/COCO/subset,target=/photos \
    --mount=type=bind,from=browser-model-exporter,source=/dfine/models,target=/dfine \
    cd /models \
    && python3 /build_browser_models.py /dfine cpu_model_elastic.tflite /photos browser_models \
    && cp cpu_model_elastic.tflite browser_models/cpu.tflite

# Makes videos smooth: RIFE 4.6 (https://github.com/hzwer/ECCV2022-RIFE, MIT License),
# as published with https://github.com/nihui/rife-ncnn-vulkan
RUN --mount=type=bind,source=docker/main/build_motion_model.py,target=/build_motion_model.py \
    --mount=type=bind,source=docker/main/RIFE_LICENSE.txt,target=/RIFE_LICENSE.txt \
    cd /models \
    && RIFE=https://raw.githubusercontent.com/nihui/rife-ncnn-vulkan/a7532fc3f9f8f008cd6eecd6f2ffe2a9698e0cf7/models/rife-v4.6 \
    && wget -q "$RIFE/flownet.param" "$RIFE/flownet.bin" \
    && echo "724569596bcd1e7b9fa50455c604777ebed99746d2ef40aa86e31b5725f1053c  flownet.param" | sha256sum -c - \
    && echo "f334ed2260149ce0188a6dcf049844e8b0cdd912e01cbcfb63553157d2508958  flownet.bin" | sha256sum -c - \
    && python3 /build_motion_model.py flownet.param flownet.bin browser_models \
    && cp /RIFE_LICENSE.txt browser_models/motion.LICENSE.txt

# Recognizes people whom somebody has named. PEOPLE_MODELS_LICENSES.txt tells more about
# the three models
RUN --mount=type=bind,source=docker/main/build_people_models.py,target=/build_people_models.py \
    --mount=type=bind,source=docker/main/PEOPLE_MODELS_LICENSES.txt,target=/PEOPLE_MODELS_LICENSES.txt \
    cd /models \
    && wget -q -O finder.onnx https://huggingface.co/opencv/face_detection_yunet/resolve/3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/face_detection_yunet_2023mar.onnx \
    && wget -q -O face.onnx https://huggingface.co/opencv/face_recognition_sface/resolve/3d7082438a6e4551e840c9b2bb60b71e8da4b524/face_recognition_sface_2021dec.onnx \
    && BODY=https://huggingface.co/OpenVINO/person-reidentification-retail-0277-fp16-ov/resolve/9e1db470db8acbb16ec37b773d3f52cd64dd29e1/person-reidentification-retail-0277 \
    && wget -q -O body.xml "$BODY.xml" \
    && wget -q -O body.bin "$BODY.bin" \
    && echo "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  finder.onnx" | sha256sum -c - \
    && echo "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79  face.onnx" | sha256sum -c - \
    && echo "8437c3b0b20d11b1cfbd6d13e970f72977ff015dd10101467d280224fd2a9361  body.xml" | sha256sum -c - \
    && echo "bff43d3d20020f8cc8bed9c88208843c7fa6cc34c5d0a92168dd9913a5cbbaec  body.bin" | sha256sum -c - \
    && python3 /build_people_models.py finder.onnx face.onnx body.xml body.bin browser_models \
    && cp /PEOPLE_MODELS_LICENSES.txt browser_models/people.LICENSES.txt

# Recognizes sounds: CED-tiny (https://huggingface.co/mispeech/ced-tiny, Apache License 2.0)
RUN --mount=type=bind,source=docker/main/build_sound_model.py,target=/build_sound_model.py \
    --mount=type=bind,source=docker/main/SOUND_MODEL_LICENSE.txt,target=/SOUND_MODEL_LICENSE.txt \
    cd /models \
    && wget -q -O sounds.onnx https://huggingface.co/mispeech/ced-tiny/resolve/ace276d29dd0bb3f3517b0fa8cf300738c409019/model.onnx \
    && echo "3890f227660be71886ff48633d11a731993e0206db8a486781412c28a0873435  sounds.onnx" | sha256sum -c - \
    && python3 /build_sound_model.py sounds.onnx browser_models \
    && cp /SOUND_MODEL_LICENSE.txt browser_models/sounds.LICENSE.txt

# Says typed sentences through a camera: Kitten TTS 2 Nano. VOICE_MODEL_LICENSE.txt tells
# more about it and the list of words of misaki
RUN --mount=type=bind,source=docker/main/build_voice_model.py,target=/build_voice_model.py \
    --mount=type=bind,source=docker/main/build_picture_model.py,target=/build_picture_model.py \
    --mount=type=bind,source=docker/main/VOICE_MODEL_LICENSE.txt,target=/VOICE_MODEL_LICENSE.txt \
    mkdir /models/voice && cd /models/voice \
    && VOICE=https://huggingface.co/KittenML/kitten-tts-2-nano/resolve/0843ae614780b04e4260c91b601e374c4b81250d \
    && wget -q -O voice.onnx "$VOICE/kitten_tts_2_nano_en.onnx" \
    && echo "3a63a18b3f5cb1dbd99d7f53cb60fdb995e23a21e98d21f9f32d378668dab98e  voice.onnx" | sha256sum -c - \
    && wget -q -O voices.npz "$VOICE/voices_en.npz" \
    && echo "8dd673489b0130f23dd32d8c8b7cd49cf454cad029eaa6f0cd8c0f386c374e3e  voices.npz" | sha256sum -c - \
    && wget -q -O vocab.json "$VOICE/vocab.json" \
    && echo "f96ba7baac25095152c28d9d23bca33685cd7411aad802f9fb1c9a3d2b06d046  vocab.json" | sha256sum -c - \
    && wget -q -O more_words.json "$VOICE/g2p/cmu_misaki_us.json" \
    && echo "ae564e1a76df3501058a5ec99d135d016759c9475042fb6c3811374daee1ef04  more_words.json" | sha256sum -c - \
    && wget -q -O speller.json "$VOICE/g2p/g2p_bart_en_us/config.json" \
    && echo "8deb3537fb29c63cd9f20d75515ae06e4c92f1b6db0703a2d45bca95b33a53a4  speller.json" | sha256sum -c - \
    && wget -q -O speller.safetensors "$VOICE/g2p/g2p_bart_en_us/model.safetensors" \
    && echo "dc4a02e62d4fcb4bb4097ecf00db89b8e1a12a549a52ab6adfbba220b80a55c5  speller.safetensors" | sha256sum -c - \
    && wget -q -O words.zip https://files.pythonhosted.org/packages/06/e9/f092172a37c0994bf1e57e0d2f3b16bd18f63b98744d6039f18a055c2ad5/misaki-0.7.4-py3-none-any.whl \
    && echo "f9cf1afc0a2c0e77dadf02ae8203d3a7c312ee67b235d3b658c08367919b17c1  words.zip" | sha256sum -c - \
    && python3 -c "import sys, zipfile; sys.stdout.buffer.write(zipfile.ZipFile('words.zip').read('misaki/data/us_gold.json'))" > words.json \
    && python3 /build_voice_model.py . ../browser_models \
    && cp /VOICE_MODEL_LICENSE.txt ../browser_models/voice.LICENSE.txt

# Reads license plates. PLATE_MODELS_LICENSES.txt tells more about the two models
RUN --mount=type=bind,source=docker/main/build_plate_models.py,target=/build_plate_models.py \
    --mount=type=bind,source=docker/main/build_people_models.py,target=/build_people_models.py \
    --mount=type=bind,source=docker/main/PLATE_MODELS_LICENSES.txt,target=/PLATE_MODELS_LICENSES.txt \
    --mount=type=bind,from=browser-model-exporter,source=/plates,target=/plates \
    cd /models \
    && wget -q -O reader.onnx https://github.com/ankandrew/cnn-ocr-lp/releases/download/arg-plates/cct_s_v2_global.onnx \
    && echo "384bbbd2cea3ef54761d3df70822ef3a349ee1a112aeafddbe0e3ba06bc6e47b  reader.onnx" | sha256sum -c - \
    && python3 /build_plate_models.py /plates/finder.onnx reader.onnx browser_models \
    && cp /PLATE_MODELS_LICENSES.txt browser_models/plates.LICENSES.txt

# Tells what's in a picture, and finds pictures by words: the two parts of SigLIP 2
# (https://huggingface.co/google/siglip2-base-patch32-256, Apache License 2.0). The
# original has 1.5 GB, what's left of it 240 MB
RUN --mount=type=bind,source=docker/main/build_picture_model.py,target=/build_picture_model.py \
    --mount=type=bind,source=docker/main/build_word_model.py,target=/build_word_model.py \
    --mount=type=bind,source=docker/main/picture_words.json,target=/picture_words.json \
    --mount=type=bind,source=docker/main/PICTURE_MODEL_LICENSE.txt,target=/PICTURE_MODEL_LICENSE.txt \
    cd /models \
    && SIGLIP=https://huggingface.co/google/siglip2-base-patch32-256/resolve/94dffa8cb1179de3e03f091dbc3917e5d5a9ae84 \
    && wget -q -O siglip.safetensors "$SIGLIP/model.safetensors" \
    && wget -q -O siglip.json "$SIGLIP/tokenizer.json" \
    && echo "7d241bb3becad218f211f480487f491df4f8c0a472ecf7afdec5615815a301f1  siglip.safetensors" | sha256sum -c - \
    && echo "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322  siglip.json" | sha256sum -c - \
    && python3 /build_picture_model.py siglip.safetensors /picture_words.json browser_models \
    && python3 /build_word_model.py siglip.safetensors siglip.json browser_models \
    && rm siglip.safetensors siglip.json \
    && cp /PICTURE_MODEL_LICENSE.txt browser_models/pictures.LICENSE.txt

####
#
# Coral Compatibility
#
# Builds libusb without udev. Needed for synology and other devices with USB coral
####
# libUSB - No Udev
FROM wget as libusb-build
ARG TARGETARCH
ARG DEBIAN_FRONTEND
ENV CCACHE_DIR /root/.ccache
ENV CCACHE_MAXSIZE 2G

# Build libUSB without udev.  Needed for Openvino NCS2 support
WORKDIR /opt
RUN apt-get update && apt-get install -y unzip build-essential automake libtool ccache pkg-config
RUN --mount=type=cache,target=/root/.ccache wget -q https://github.com/libusb/libusb/archive/v1.0.26.zip -O v1.0.26.zip && \
    unzip v1.0.26.zip && cd libusb-1.0.26 && \
    ./bootstrap.sh && \
    ./configure CC='ccache gcc' CCX='ccache g++' --disable-udev --enable-shared && \
    make -j $(nproc --all)
RUN apt-get update && \
    apt-get install -y --no-install-recommends libusb-1.0-0-dev && \
    rm -rf /var/lib/apt/lists/*
WORKDIR /opt/libusb-1.0.26/libusb
RUN /bin/mkdir -p '/usr/local/lib' && \
    /bin/bash ../libtool  --mode=install /usr/bin/install -c libusb-1.0.la '/usr/local/lib' && \
    /bin/mkdir -p '/usr/local/include/libusb-1.0' && \
    /usr/bin/install -c -m 644 libusb.h '/usr/local/include/libusb-1.0' && \
    /bin/mkdir -p '/usr/local/lib/pkgconfig' && \
    cd  /opt/libusb-1.0.26/ && \
    /usr/bin/install -c -m 644 libusb-1.0.pc '/usr/local/lib/pkgconfig' && \
    ldconfig

FROM wget AS models

# Get model and labels
RUN wget -qO edgetpu_model.tflite https://github.com/google-coral/test_data/raw/release-frogfish/ssdlite_mobiledet_coco_qat_postprocess_edgetpu.tflite
COPY --from=cpu-model-converter /models/cpu_model.tflite /models/cpu_model_elastic.tflite ./
COPY --from=browser-model-converter /models/browser_models browser_models/
COPY labelmap.txt .
# Copy OpenVino model
COPY --from=ov-converter /models/ssdlite_mobilenet_v2.xml openvino-model/
COPY --from=ov-converter /models/ssdlite_mobilenet_v2.bin openvino-model/
RUN wget -q https://github.com/openvinotoolkit/open_model_zoo/raw/master/data/dataset_classes/coco_91cl_bkgr.txt -O openvino-model/coco_91cl_bkgr.txt && \
    sed -i 's/truck/car/g' openvino-model/coco_91cl_bkgr.txt
# Get Audio Model and labels
RUN wget -qO - https://www.kaggle.com/api/v1/models/google/yamnet/tfLite/classification-tflite/1/download | tar xvz && mv 1.tflite cpu_audio_model.tflite
COPY audio-labelmap.txt .

RUN chmod -R a+rX /rootfs


FROM wget AS s6-overlay
ARG TARGETARCH
RUN --mount=type=bind,source=docker/main/install_s6_overlay.sh,target=/deps/install_s6_overlay.sh \
    /deps/install_s6_overlay.sh


FROM base AS wheels
ARG DEBIAN_FRONTEND
ARG TARGETARCH
ARG DEBUG=false

# Use a separate container to build wheels to prevent build dependencies in final image
RUN apt-get -qq update \
    && apt-get -qq install -y \
    apt-transport-https wget unzip \
    && apt-get -qq update \
    && apt-get -qq install -y \
    python3.11 \
    python3.11-dev \
    # opencv dependencies
    build-essential cmake git pkg-config libgtk-3-dev \
    libavcodec-dev libavformat-dev libswscale-dev libv4l-dev \
    libxvidcore-dev libx264-dev libjpeg-dev libpng-dev libtiff-dev \
    gfortran openexr libatlas-base-dev libssl-dev\
    libtbbmalloc2 libtbb-dev libdc1394-dev libopenexr-dev \
    libgstreamer-plugins-base1.0-dev libgstreamer1.0-dev \
    # sqlite3 dependencies
    tclsh \
    # scipy dependencies
    gcc gfortran libopenblas-dev liblapack-dev && \
    rm -rf /var/lib/apt/lists/*

RUN update-alternatives --install /usr/bin/python3 python3 /usr/bin/python3.11 1

RUN wget -q https://bootstrap.pypa.io/get-pip.py -O get-pip.py \
    && sed -i 's/args.append("setuptools")/args.append("setuptools==77.0.3")/' get-pip.py \
    && python3 get-pip.py "pip"

COPY docker/main/requirements-dev.txt /requirements-dev.txt

# Build pysqlite3 from source
COPY docker/main/build_pysqlite3.sh /build_pysqlite3.sh
RUN /build_pysqlite3.sh

COPY docker/main/requirements-wheels.txt /requirements-wheels.txt
RUN pip3 wheel --wheel-dir=/wheels -r /requirements-wheels.txt && \
    if [ "$DEBUG" = "true" ]; then \
        pip3 wheel --wheel-dir=/wheels -r /requirements-dev.txt; \
    fi

# Build Rust microservices
# Two-phase build: compile deps first (cacheable), then real sources.
FROM base AS rust-builder
ARG DEBIAN_FRONTEND
ARG RUST_VERSION=1.88.0

# libzmq3-dev/libssl-dev are NOT needed: zmq-sys always builds libzmq from
# vendored source (static link, no runtime .so in the final image), and TLS
# goes through rustls. build-essential provides the C/C++ toolchain zeromq-src
# compiles with.
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates build-essential pkg-config \
    && rm -rf /var/lib/apt/lists/*

# Install Rust via rustup (non-interactive). Download to a file first — a
# `curl | sh` pipe exits 0 even when curl fails, which caches a broken layer
# with no toolchain installed.
RUN curl --proto '=https' --tlsv1.2 -sSf -o /tmp/rustup-init.sh https://sh.rustup.rs \
    && sh /tmp/rustup-init.sh -y --default-toolchain ${RUST_VERSION} --profile minimal \
    && rm /tmp/rustup-init.sh \
    && /root/.cargo/bin/cargo --version
ENV PATH="/root/.cargo/bin:${PATH}"

# Phase 1: cache dependency compilation using stub sources
COPY rust/Cargo.toml rust/Cargo.lock /build/rust/
COPY rust/common/Cargo.toml /build/rust/common/
COPY rust/storage-daemon/Cargo.toml /build/rust/storage-daemon/
COPY rust/encrypted-storage/Cargo.toml /build/rust/encrypted-storage/
COPY rust/detection-bridge/Cargo.toml /build/rust/detection-bridge/
COPY rust/comms-dispatcher/Cargo.toml /build/rust/comms-dispatcher/

# Create stub sources so Cargo can resolve and pre-compile all dependencies.
# Every target declared in the Cargo.tomls needs a stub file: all four daemons
# have a bin target, and encrypted-storage additionally declares [lib].
RUN mkdir -p /build/rust/common/src \
    && echo "pub fn stub() {}" > /build/rust/common/src/lib.rs \
    && for crate in storage-daemon encrypted-storage detection-bridge comms-dispatcher; do \
       mkdir -p /build/rust/$crate/src \
       && echo "fn main() {}" > /build/rust/$crate/src/main.rs; \
    done \
    && echo "pub fn stub() {}" > /build/rust/encrypted-storage/src/lib.rs

WORKDIR /build/rust
RUN --mount=type=cache,target=/root/.cargo/registry \
    --mount=type=cache,target=/root/.cargo/git \
    --mount=type=cache,target=/build/rust/target \
    export PATH="/root/.cargo/bin:$PATH" \
    && cargo build --release --workspace

# Phase 2: copy real sources and rebuild (only changed crates recompile).
# Touch the sources so their mtimes are newer than the stub build artifacts —
# otherwise cargo can skip recompiling and ship the empty stub binaries.
COPY rust/ /build/rust/
RUN --mount=type=cache,target=/root/.cargo/registry \
    --mount=type=cache,target=/root/.cargo/git \
    --mount=type=cache,target=/build/rust/target \
    export PATH="/root/.cargo/bin:$PATH" \
    && find /build/rust -name target -prune -o -name '*.rs' -exec touch {} + \
    && cargo build --release --workspace \
    && install -m 755 target/release/storage-daemon /usr/local/bin/storage-daemon \
    && install -m 755 target/release/encrypted-storage /usr/local/bin/encrypted-storage \
    && install -m 755 target/release/detection-bridge /usr/local/bin/detection-bridge \
    && install -m 755 target/release/comms-dispatcher /usr/local/bin/comms-dispatcher

# Collect deps in a single layer
FROM scratch AS deps-rootfs
COPY --from=nginx /usr/local/nginx/ /usr/local/nginx/
COPY --from=sqlite-vec /usr/local/lib/ /usr/local/lib/
COPY --from=intel-media-driver /rootfs/ /
COPY --from=go2rtc /rootfs/ /
COPY --from=libusb-build /usr/local/lib /usr/local/lib
COPY --from=tempio /rootfs/ /
COPY --from=s6-overlay /rootfs/ /
COPY --from=models /rootfs/ /
COPY docker/main/rootfs/ /
COPY --from=rust-builder /usr/local/bin/storage-daemon /usr/local/bin/
COPY --from=rust-builder /usr/local/bin/encrypted-storage /usr/local/bin/
COPY --from=rust-builder /usr/local/bin/detection-bridge /usr/local/bin/
COPY --from=rust-builder /usr/local/bin/comms-dispatcher /usr/local/bin/


# Frigate deps (ffmpeg, python, nginx, go2rtc, s6-overlay, etc)
FROM slim-base AS deps
LABEL org.opencontainers.image.source="https://github.com/blakeblackshear/frigate"

ARG TARGETARCH
ARG BASE_IMAGE

ARG DEBIAN_FRONTEND
# http://stackoverflow.com/questions/48162574/ddg#49462622
ARG APT_KEY_DONT_WARN_ON_DANGEROUS_USAGE=DontWarn

# https://github.com/NVIDIA/nvidia-docker/wiki/Installation-(Native-GPU-Support)
ENV NVIDIA_VISIBLE_DEVICES=all
ENV NVIDIA_DRIVER_CAPABILITIES="compute,video,utility"

# Disable tokenizer parallelism warning
# https://stackoverflow.com/questions/62691279/how-to-disable-tokenizers-parallelism-true-false-warning/72926996#72926996
ENV TOKENIZERS_PARALLELISM=true
# https://github.com/huggingface/transformers/issues/27214
ENV TRANSFORMERS_NO_ADVISORY_WARNINGS=1

# Set OpenCV ffmpeg loglevel to fatal: https://ffmpeg.org/doxygen/trunk/log_8h.html
ENV OPENCV_FFMPEG_LOGLEVEL=8

# Set NumPy to ignore getlimits warning
ENV PYTHONWARNINGS="ignore:::numpy.core.getlimits"

# Set HailoRT to disable logging
ENV HAILORT_LOGGER_PATH=NONE

# Disable ONNX Runtime's usage telemetry to Microsoft
ENV ORT_DISABLE_TELEMETRY=1

# TensorFlow C++ logging suppression (must be set before import)
# TF_CPP_MIN_LOG_LEVEL: 0=all, 1=INFO+, 2=WARNING+, 3=ERROR+ (we use 3 for errors only)
ENV TF_CPP_MIN_LOG_LEVEL=3
# Suppress verbose logging from TensorFlow C++ code
ENV TF_CPP_MIN_VLOG_LEVEL=3
# Disable oneDNN optimization messages ("optimized with oneDNN...")
ENV TF_ENABLE_ONEDNN_OPTS=0
# Suppress AutoGraph verbosity during conversion
ENV AUTOGRAPH_VERBOSITY=0
# Google Logging (GLOG) suppression for TensorFlow components
ENV GLOG_minloglevel=3
ENV GLOG_logtostderr=0

ENV PATH="/usr/local/go2rtc/bin:/usr/local/tempio/bin:/usr/local/nginx/sbin:${PATH}"

# Install dependencies
RUN --mount=type=bind,source=docker/main/install_deps.sh,target=/deps/install_deps.sh \
    /deps/install_deps.sh

# Runtime users. frigate may be remapped at start via PUID/PGID (init-usermod)
# or replaced entirely with docker's --user. go2rtc is intentionally separate
# and more restricted. frigate-data is the shared group for /config access.
# -o tolerates variant base images that already contain uid/gid 1000.
RUN groupadd -o --gid 1000 frigate \
    && useradd -o --uid 1000 --gid frigate --no-create-home --shell /usr/sbin/nologin frigate \
    && groupadd --system go2rtc \
    && useradd --system --gid go2rtc --no-create-home --shell /usr/sbin/nologin go2rtc \
    && groupadd --system frigate-data \
    && usermod -aG frigate-data frigate \
    && usermod -aG frigate-data go2rtc \
    && for grp in video render plugdev audio; do \
         if getent group "$grp" >/dev/null; then \
           usermod -aG "$grp" frigate && usermod -aG "$grp" go2rtc; \
         fi; \
       done

ENV DEFAULT_FFMPEG_VERSION="8.0"
ENV INCLUDED_FFMPEG_VERSIONS="${DEFAULT_FFMPEG_VERSION}:7.0:5.0"

RUN wget -q https://bootstrap.pypa.io/get-pip.py -O get-pip.py \
    && sed -i 's/args.append("setuptools")/args.append("setuptools==77.0.3")/' get-pip.py \
    && python3 get-pip.py "pip"

RUN --mount=type=bind,from=wheels,source=/wheels,target=/deps/wheels \
    pip3 install -U /deps/wheels/*.whl

# The Hailo, MemryX, and Axera runtimes are installed at first start by
# frigate/util/runtime_deps.py, only when that detector is configured.
# Axera's native libraries are bind mounted from the host.
ENV PATH="${PATH}:/usr/bin/axcl"
ENV LD_LIBRARY_PATH="${LD_LIBRARY_PATH}:/usr/lib/axcl"

COPY --from=deps-rootfs / /

RUN ldconfig

EXPOSE 5000
EXPOSE 8554
EXPOSE 8555/tcp 8555/udp

# Configure logging to prepend timestamps, log to stdout, keep 0 archives and rotate on 10MB
ENV S6_LOGGING_SCRIPT="T 1 n0 s10000000 T"
# Do not fail on long-running download scripts
ENV S6_CMD_WAIT_FOR_SERVICES_MAXTIME=0
# Allow running with a read-only root filesystem: s6 copies its scan dir into
# /run and executes service scripts from there, so /run must allow exec
ENV S6_READ_ONLY_ROOT=1

ENTRYPOINT ["/init"]
CMD []

HEALTHCHECK --start-period=300s --start-interval=5s --interval=15s --timeout=5s --retries=3 \
    CMD test -f /dev/shm/.frigate-is-stopping && exit 0; curl --fail --silent --show-error http://127.0.0.1:5000/api/version || exit 1

# Frigate deps with Node.js and NPM for devcontainer
FROM deps AS devcontainer

# /config here is the developer's bind-mounted checkout, not a data volume, so
# the prepare ownership sweep must not run: it would chown the source tree to
# the runtime uid and lock out any container user that isn't 1000.
ENV FRIGATE_RUN_AS_ROOT=true

# Do not start the actual Frigate service on devcontainer as it will be started by VS Code
# But start a fake service for simulating the logs
COPY docker/main/fake_frigate_run /etc/s6-overlay/s6-rc.d/frigate/run

# Create symbolic link to the frigate source code, as go2rtc's create_config.sh uses it
RUN mkdir -p /opt/frigate \
    && ln -svf /workspace/frigate/frigate /opt/frigate/frigate

# Install Node 22
RUN curl -SLO https://deb.nodesource.com/nsolid_setup_deb.sh && \
    chmod 500 nsolid_setup_deb.sh && \
    ./nsolid_setup_deb.sh 22 && \
    apt-get install nodejs -y \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g npm@10

WORKDIR /workspace/frigate

RUN apt-get update \
    && apt-get install make -y \
    && rm -rf /var/lib/apt/lists/*

# Shared libraries the Playwright Chromium used by the web E2E tests needs.
# `playwright install-deps` can't be used here because it picks package names
# from /etc/os-release, which doesn't match the bookworm apt sources.
RUN apt-get update \
    && apt-get install -y \
    libnspr4 libnss3 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 \
    libxcomposite1 libxdamage1 libxrandr2 libgbm1 libxkbcommon0 libasound2 \
    && rm -rf /var/lib/apt/lists/*

RUN --mount=type=bind,source=./docker/main/requirements-dev.txt,target=/workspace/frigate/requirements-dev.txt \
    pip3 install -r requirements-dev.txt

HEALTHCHECK NONE

CMD ["sleep", "infinity"]


# Frigate web build
# This should be architecture agnostic, so speed up the build on multiarch by not using QEMU.
FROM --platform=$BUILDPLATFORM node:22 AS web-build

WORKDIR /work
COPY web/package.json web/package-lock.json ./
RUN npm install

COPY web/ ./
# the pages of the documentation that the web app shows
COPY docs/docs/ /docs/docs/
RUN npm run build \
    && mv dist/BASE_PATH/monacoeditorwork/* dist/assets/ \
    && rm -rf dist/BASE_PATH \
    && gzip -9 --keep dist/assets/*.wasm

# Collect final files in a single layer
FROM scratch AS rootfs

WORKDIR /opt/frigate/
COPY frigate frigate/
COPY migrations migrations/
COPY --from=web-build /work/dist/ web/

# Frigate final container
FROM deps AS frigate

WORKDIR /opt/frigate/
COPY --from=rootfs / /

# frigate/version.py is generated by `make version` and gitignored; create a
# fallback so `docker compose build` works from a fresh clone without make
ARG VERSION_FALLBACK=0.19.0-dev
RUN [ -f frigate/version.py ] || echo "VERSION = \"${VERSION_FALLBACK}\"" > frigate/version.py
ENV FRIGATE_IMAGE_VARIANT=standard

# Pre-compile bytecode so a read-only rootfs doesn't force re-parsing the
# source tree on every boot (pip-installed packages are already compiled)
RUN python3 -m compileall -q -j0 /opt/frigate/frigate
