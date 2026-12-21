#!/usr/bin/env bash
# Muestreo ligero de CPU, RAM, GPU, swap/zram, red y perfil de energía.
# Una sola instancia global; entrega una línea por segundo.
set -u

prev_total=
prev_idle=
prev_rx=
prev_tx=
prev_iface=
power_profile=balanced
tick=0

# Sensores de GPU disponibles, resueltos una sola vez.
# - AMD (amdgpu): gpu_busy_percent directo.
# - Intel (i915): porcentaje de tiempo fuera de RC6 (delta de rc6_residency_ms).
# - NVIDIA: sólo se consulta si el dGPU ya está despierto, para no despertar
#   la GPU dedicada de un portátil híbrido solo por muestrear.
amd_busy_path=
intel_rc6_path=
nvidia_dir=
for f in /sys/class/drm/card*/device/gpu_busy_percent; do
    if [[ -r "$f" ]]; then
        amd_busy_path=$f
        break
    fi
done
for f in /sys/class/drm/card*/gt/gt*/rc6_residency_ms; do
    if [[ -r "$f" ]]; then
        intel_rc6_path=$f
        break
    fi
done
for d in /sys/class/drm/card*/device; do
    if [[ -r "$d/vendor" ]] && [[ "$(<"$d/vendor")" == "0x10de" ]]; then
        nvidia_dir=$(readlink -f "$d" 2>/dev/null)
        break
    fi
done
have_nvidia_smi=0
command -v nvidia-smi >/dev/null 2>&1 && have_nvidia_smi=1
prev_rc6=
prev_rc6_time=

while true; do
    tick=$((tick + 1))

    # CPU agregada desde /proc/stat.
    read -r _ user nice system idle iowait irq softirq steal _ < /proc/stat || break
    total=$((user + nice + system + idle + iowait + irq + softirq + steal))
    idle_total=$((idle + iowait))

    if [[ -n "${prev_total:-}" ]]; then
        delta=$((total - prev_total))
        idle_delta=$((idle_total - prev_idle))
        if (( delta > 0 )); then
            cpu=$(( (100 * (delta - idle_delta) + delta / 2) / delta ))
        else
            cpu=0
        fi
    else
        cpu=0
    fi

    prev_total=$total
    prev_idle=$idle_total

    # RAM y swap/zram desde /proc/meminfo sin subshells ni awk.
    mem_total=0
    mem_available=0
    swap_total=0
    swap_free=0
    while IFS=": " read -r key val _; do
        case "$key" in
            MemTotal) mem_total=$val ;;
            MemAvailable) mem_available=$val ;;
            SwapTotal) swap_total=$val ;;
            SwapFree) swap_free=$val ;;
        esac
    done < /proc/meminfo

    if (( mem_total > 0 )); then
        ram=$(( (100 * (mem_total - mem_available) + mem_total / 2) / mem_total ))
    else
        ram=0
    fi

    if (( swap_total > 0 )); then
        swap=$(( (100 * (swap_total - swap_free) + swap_total / 2) / swap_total ))
    else
        swap=0
    fi

    gpu=0

    # GPU AMD (amdgpu).
    if [[ -n "$amd_busy_path" ]]; then
        read -r gpu < "$amd_busy_path" 2>/dev/null || gpu=0
    fi

    # GPU Intel (i915): rc6_residency_ms es el tiempo acumulado que la GPU
    # pasa dormida en RC6. La fracción fuera de RC6 entre dos muestras es el
    # uso de la GPU.
    if [[ -n "$intel_rc6_path" ]]; then
        rc6_now=
        read -r rc6_now < "$intel_rc6_path" 2>/dev/null || rc6_now=
        read -r uptime _ < /proc/uptime
        now_ms=$(( ${uptime%.*} * 1000 + 10#${uptime#*.} * 10 ))
        if [[ -n "$rc6_now" && -n "$prev_rc6" && -n "$prev_rc6_time" ]]; then
            elapsed=$(( now_ms - prev_rc6_time ))
            if (( elapsed > 0 )); then
                idle=$(( (rc6_now - prev_rc6) * 100 / elapsed ))
                intel_gpu=$(( 100 - idle ))
                (( intel_gpu < 0 )) && intel_gpu=0
                (( intel_gpu > 100 )) && intel_gpu=100
                (( intel_gpu > gpu )) && gpu=$intel_gpu
            fi
        fi
        prev_rc6=$rc6_now
        prev_rc6_time=$now_ms
    fi

    # GPU NVIDIA: nvidia-smi despierta el dGPU si está suspendido, así que
    # solo se consulta cuando el runtime status ya está activo.
    if (( have_nvidia_smi )) && [[ -n "$nvidia_dir" ]]; then
        nv_state=active
        [[ -r "$nvidia_dir/power/runtime_status" ]] \
            && read -r nv_state < "$nvidia_dir/power/runtime_status"
        if [[ "$nv_state" != "suspended" ]]; then
            nvidia_gpu=0
            while IFS= read -r line; do
                [[ "$line" =~ ^[0-9]+$ ]] || continue
                (( line > nvidia_gpu )) && nvidia_gpu=$line
            done < <(nvidia-smi --query-gpu=utilization.gpu \
                --format=csv,noheader,nounits 2>/dev/null)
            (( nvidia_gpu > gpu )) && gpu=$nvidia_gpu
            (( gpu > 100 )) && gpu=100
        fi
    fi

    # Red: interfaz por defecto en cache (evita llamar a ip/awk cada segundo).
    if [[ -z "${iface:-}" || ! -d "/sys/class/net/$iface" ]]; then
        iface=""
        if [[ -r /proc/net/route ]]; then
            while read -r ifn dest _; do
                if [[ "$dest" == "00000000" ]]; then
                    iface="$ifn"
                    break
                fi
            done < /proc/net/route
        fi
        if [[ -z "$iface" ]]; then
            for d in /sys/class/net/*; do
                bn="${d##*/}"
                if [[ "$bn" != "lo" && "$bn" != "*" ]]; then
                    iface="$bn"
                    break
                fi
            done
        fi

        # Tope de 100 Mbps para el porcentaje: en enlaces de 1 Gbps o WiFi
        # (que no expone una velocidad válida) 1 % son 10 Mbps y el uso
        # normal de la red se queda siempre en 0.
        speed=100
        if [[ -n "${iface:-}" && -r "/sys/class/net/$iface/speed" ]]; then
            read -r speed < "/sys/class/net/$iface/speed" 2>/dev/null || speed=100
            if ! [[ "$speed" =~ ^[0-9]+$ ]] || (( speed <= 0 || speed > 100 )); then
                speed=100
            fi
        fi
    fi

    net=0
    if [[ -n "${iface:-}" ]]; then
        rx=0
        tx=0
        [[ -r "/sys/class/net/$iface/statistics/rx_bytes" ]] && read -r rx < "/sys/class/net/$iface/statistics/rx_bytes"
        [[ -r "/sys/class/net/$iface/statistics/tx_bytes" ]] && read -r tx < "/sys/class/net/$iface/statistics/tx_bytes"

        if [[ "$iface" == "${prev_iface:-}" && -n "${prev_rx:-}" && -n "${prev_tx:-}" ]]; then
            bytes=$(( (rx - prev_rx) + (tx - prev_tx) ))
            if (( bytes < 0 )); then
                bytes=0
            fi

            net=$(( (bytes * 8 * 100 + speed * 500000)
                / (speed * 1000000) ))
            if (( net > 100 )); then
                net=100
            fi
        fi

        prev_iface=$iface
        prev_rx=$rx
        prev_tx=$tx
    fi

    # Perfil de energía; lo consulta caparazon-wm (Solid en Plasma,
    # power-profiles-daemon en niri) cada 6 s para ahorrar CPU y D-Bus.
    if (( tick % 6 == 1 )); then
        profile=$(caparazon-wm power-profile 2>/dev/null \
            | sed -n 's/.*"profile": *"\([^"]*\)".*/\1/p')
        case "$profile" in
            performance|balanced|power-saver) power_profile=$profile ;;
        esac
    fi

    # Temperatura de la CPU: sensor k10temp/corelist de /sys/class/hwmon.
    # Se mide en miligrados; el script entrega los grados.
    temp=0
    for h in /sys/class/hwmon/hwmon*; do
        name=""
        [[ -r "$h/name" ]] && read -r name < "$h/name"
        case "$name" in
            coretemp|k10temp|zenpower)
                if [[ -r "$h/temp1_input" ]]; then
                    read -r milli < "$h/temp1_input"
                    temp=$((milli / 1000))
                fi
                break
                ;;
        esac
    done

    printf '%s %s %s %s %s %s %s\n' \
        "$cpu" "$ram" "$gpu" "$swap" "$net" "$power_profile" "$temp"
    sleep 1
done
