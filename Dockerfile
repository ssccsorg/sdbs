FROM --platform=linux/amd64 mcr.microsoft.com/devcontainers/base:ubuntu-24.04

# Integrated management of environment variables
ENV QUARTO_VER="1.9.35" \
    C2PA_VER="0.29.0" \
    PIP_BREAK_SYSTEM_PACKAGES=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    UV_TOOL_DIR=/opt/uv-tools \
    # Avoid Pandoc emulation crashes (required when using Apple Silicon)
    GHCRTS="-V0" \
    LUAOTFLOD_CACHE_DIR="/tmp/luaotfload-cache" \
    TEXMFVAR="/tmp/texmf-var" \
    PATH="/opt/quarto/bin:/opt/tinytex/bin/x86_64-linux:/usr/local/bin:${PATH}"

# Copy UV binary
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Install system packages and external tools (minimize layers)
RUN sed -i 's/archive.ubuntu.com/azure.archive.ubuntu.com/g' /etc/apt/sources.list.d/ubuntu.sources && \
    sed -i 's/security.ubuntu.com/azure.archive.ubuntu.com/g' /etc/apt/sources.list.d/ubuntu.sources && \
    apt-get update && apt-get install -y --no-install-recommends \
    python3 python-is-python3 graphviz librsvg2-bin wget curl ca-certificates sudo \
    xz-utils \
    fonts-noto-cjk \
    fonts-inter \
    fonts-jetbrains-mono \
    && apt-get clean -y && rm -rf /var/lib/apt/lists/* \
    # Install Quarto
    && wget -q "https://github.com/quarto-dev/quarto-cli/releases/download/v${QUARTO_VER}/quarto-${QUARTO_VER}-linux-amd64.tar.gz" \
    && mkdir -p /opt/quarto \
    && tar -xzf "quarto-${QUARTO_VER}-linux-amd64.tar.gz" -C /opt/quarto --strip-components=1 \
    && rm "quarto-${QUARTO_VER}-linux-amd64.tar.gz" \
    # Install c2patool; from 0.29.0 the asset carries no project prefix, and -f
    # turns a renamed asset into a 404 instead of handing HTML to tar.
    && curl -fsSL "https://github.com/contentauth/c2patool/releases/download/v${C2PA_VER}/v${C2PA_VER}-x86_64-unknown-linux-gnu.tar.gz" -o /tmp/c2patool.tar.gz \
    && tar -xzf /tmp/c2patool.tar.gz -C /tmp \
    && mv /tmp/c2patool/c2patool /usr/local/bin/ \
    && chmod +x /usr/local/bin/c2patool \
    && rm -rf /tmp/c2patool*

# The programs a signed build reads its key through, and the one that creates an
# identity for a run that has none. They live outside the Python package, so the
# image carries them where C2PA_SIGNER_PATH can name them.
COPY scripts/c2pa-signer scripts/c2pa-make-identity /usr/local/lib/sdbs/
RUN chmod 0755 /usr/local/lib/sdbs/c2pa-signer /usr/local/lib/sdbs/c2pa-make-identity

# Install binary
RUN uv tool install rumdl

# Install TinyTeX and LaTeX packages.
# The release is pinned and fetched by URL, because `quarto install tinytex` asks
# the GitHub API for the latest release and that call fails intermittently on a
# shared runner.  The asset is the maximal package that installer fetched, so a
# render needs none installed on demand.  The packages below still float: tlmgr
# reads the repository named here, and the update moves the tree to the next TeX
# Live release on its own.  The redirector names a mirror per request, and the
# mirror it named for this runner stalled while tlmgr reloaded the database, so
# the repositories are tried in the order this build has reached and the
# redirector is the last try.
ARG TINYTEX_VERSION=v2026.11
ARG TINYTEX_SHA256=50e68059058db770a28bcca44d5a323cb57fc10d470017c858404aafeaac9dd7
RUN set -eu; \
    curl -fsSL -o /tmp/tinytex.tar.xz \
        "https://github.com/rstudio/tinytex-releases/releases/download/${TINYTEX_VERSION}/TinyTeX-linux-x86_64-${TINYTEX_VERSION}.tar.xz"; \
    echo "${TINYTEX_SHA256}  /tmp/tinytex.tar.xz" | sha256sum -c -; \
    mkdir -p /opt/tinytex; \
    tar -xJf /tmp/tinytex.tar.xz -C /opt/tinytex --strip-components=1; \
    rm /tmp/tinytex.tar.xz; \
    /opt/tinytex/bin/x86_64-linux/tlmgr path add; \
    chmod -R 755 /opt/tinytex; \
    ok=0; \
    for repo in \
        https://ctan.math.utah.edu/ctan/tex-archive/systems/texlive/tlnet \
        https://ctan.math.illinois.edu/systems/texlive/tlnet \
        https://mirror.ctan.org/systems/texlive/tlnet; do \
        echo "tlmgr: trying $repo"; \
        if /opt/tinytex/bin/x86_64-linux/tlmgr option repository "$repo" \
            && /opt/tinytex/bin/x86_64-linux/tlmgr update --self \
            && /opt/tinytex/bin/x86_64-linux/tlmgr update --all \
            && /opt/tinytex/bin/x86_64-linux/tlmgr install \
                babel-english \
                everypage \
                background \
                tcolorbox \
                tikzfill \
                pdfcol \
                caption \
                koma-script \
                libertinus-fonts \
                libertinus-type1 \
                libertinust1math \
                newtx \
                microtype \
                beamer \
                translator \
                luatexbase \
                xecjk \
            && /opt/tinytex/bin/x86_64-linux/luaotfload-tool --list=config; then \
            ok=1; \
            break; \
        fi; \
        echo "tlmgr: $repo did not complete; trying the next repository"; \
    done; \
    test "$ok" = 1

# Install Python dependencies for documentation rendering
# jupyter is required for Quarto Jupyter engine; the rest are used by
# Python code blocks in QMD files (plotly, networkx, scipy, etc.)
# pytest is needed for the test suite (tests/run.sh).
RUN uv pip install --system --break-system-packages \
        PyYAML>=6.0 \
        graphviz>=0.20 \
        ipython>=8.0 \
        plotly>=5.0 \
        jupyter \
        matplotlib>=3.0 \
        numpy>=1.21 \
        cairosvg \
        jupyter-cache \
        scipy \
        networkx \
        requests \
        pytest\
        pytest-timeout

# Install SDBS, the engine only. The reference plugins are not part of the
# package; they are placed beside the image and named on the plugin path, the
# same way a consumer provides a plugin for sdb to call.
COPY . /tmp/sdb
RUN uv pip install --system --break-system-packages /tmp/sdb \
    && mkdir -p /usr/local/share/sdbs \
    && cp -r /tmp/sdb/plugins /usr/local/share/sdbs/plugins \
    && rm -rf /tmp/sdb
ENV SDB_PLUGIN_PATH=/usr/local/share/sdbs/plugins

# Install third-party license notices for components redistributed in this image
COPY NOTICE.md /usr/local/share/licenses/NOTICE.md
RUN mkdir -p /usr/local/share/licenses/pandoc \
    && cd /opt \
    && find quarto tinytex uv-tools -type f \( -iname 'license*' -o -iname 'copying*' -o -iname 'gpl*' -o -iname 'lppl*' \) -exec cp --parents -t /usr/local/share/licenses {} + \
    && if [ -f /usr/share/common-licenses/GPL-2 ]; then \
         cp /usr/share/common-licenses/GPL-2 /usr/local/share/licenses/pandoc/COPYING-GPL-2.0; \
       else \
         printf '%s\n' "GPL-2.0-or-later text: https://www.gnu.org/licenses/old-licenses/gpl-2.0.txt" > /usr/local/share/licenses/pandoc/README; \
       fi
