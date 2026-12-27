# SPDX-License-Identifier: MIT
FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG OSS_CAD_SUITE_DATE=20261226
ARG TARGETARCH

# Base build, C++20, Python, and KiCad toolchain
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    xz-utils \
    build-essential \
    cmake \
    ninja-build \
    g++ \
    clang \
    python3 \
    python3-pip \
    python3-venv \
    pkg-config \
    iverilog \
    tshark \
    software-properties-common \
    && add-apt-repository -y ppa:kicad/kicad-9.0-releases \
    && apt-get update \
    && apt-get install -y --no-install-recommends kicad kicad-footprints kicad-symbols \
    && rm -rf /var/lib/apt/lists/*

# OSS CAD Suite, version as in .github/workflows/ci.yml: yosys, nextpnr-ice40, icestorm, verilator, sby, yices2, z3
RUN set -eux; \
    ARCH="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "${ARCH}" in \
        amd64|x86_64) OSS_ARCH="linux-x64" ;; \
        arm64|aarch64) OSS_ARCH="linux-arm64" ;; \
        *) echo "Unsupported architecture: ${ARCH}" >&2; exit 1 ;; \
    esac; \
    DATE_HYPHEN="$(echo "${OSS_CAD_SUITE_DATE}" | sed -E 's/([0-9]{4})([0-9]{2})([0-9]{2})/\1-\2-\3/')"; \
    TARBALL="oss-cad-suite-${OSS_ARCH}-${OSS_CAD_SUITE_DATE}.tgz"; \
    URL="https://github.com/YosysHQ/oss-cad-suite-build/releases/download/${DATE_HYPHEN}/${TARBALL}"; \
    curl -fL "${URL}" -o "/tmp/${TARBALL}"; \
    tar -xzf "/tmp/${TARBALL}" -C /opt; \
    rm -f "/tmp/${TARBALL}"

# Dedicated Python virtual environment for verification, register generation, and EDA scripting.
# It comes first in PATH and links to Ubuntu's Icarus Verilog: the one in OSS CAD Suite brings its
# own C library, which does not fit the Python that cocotb starts inside the simulator.
# Generated register files depend on the PeakRDL versions. Keep .github/workflows/ci.yml in step.
RUN python3 -m venv /opt/or25-venv \
    && /opt/or25-venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/or25-venv/bin/pip install --no-cache-dir \
        pytest \
        pytest-cov \
        cocotb==2.1.0 \
        peakrdl==1.5.0 \
        peakrdl-regblock==1.3.1 \
        peakrdl-cheader==1.2.0 \
        systemrdl-compiler==1.33.0 \
        pyyaml \
    && ln -s /usr/bin/iverilog /usr/bin/vvp /opt/or25-venv/bin/

# The driver tests compile the gateware with this Verilator
ENV VERILATOR_ROOT=/opt/oss-cad-suite/share/verilator
ENV PATH="/opt/or25-venv/bin:/opt/oss-cad-suite/bin:${PATH}"

WORKDIR /workspaces/openring25
