# EasyHotSpot appliance image — builds an importable OVA (VirtualBox / VMware / Proxmox)
#   cd packaging/ova && ./build-ova.sh            (VirtualBox builder → .ova)
#   cd packaging/ova && ./build-ova.sh qemu       (headless QEMU builder → .qcow2 + .ova)
packer {
  required_plugins {
    virtualbox = { source = "github.com/hashicorp/virtualbox", version = ">= 1.0.5" }
    qemu       = { source = "github.com/hashicorp/qemu", version = ">= 1.1.0" }
  }
}

variable "iso_url"      { type = string }
variable "iso_checksum" { type = string }
variable "version"      { type = string  default = "1.0.0" }
variable "disk_mb"      { type = number  default = 16384 }
variable "memory"       { type = number  default = 2048 }
variable "cpus"         { type = number  default = 2 }

locals {
  name = "EasyHotSpot-${var.version}"
  boot = ["<esc><wait>", "auto preseed/url=http://{{ .HTTPIP }}:{{ .HTTPPort }}/preseed.cfg ",
          "debian-installer=en_US.UTF-8 locale=en_US.UTF-8 keymap=us hostname=easyhotspot domain=local ",
          "netcfg/choose_interface=auto fb=false debconf/frontend=noninteractive<enter>"]
}

source "virtualbox-iso" "ehs" {
  vm_name              = local.name
  guest_os_type        = "Debian_64"
  iso_url              = var.iso_url
  iso_checksum         = var.iso_checksum
  cpus                 = var.cpus
  memory               = var.memory
  disk_size            = var.disk_mb
  hard_drive_interface = "sata"
  http_directory       = "http"
  boot_wait            = "5s"
  boot_command         = local.boot
  ssh_username         = "ehsbuild"
  ssh_password         = "ehsbuild"
  ssh_timeout          = "60m"
  shutdown_command     = "echo ehsbuild | sudo -S /usr/local/sbin/ehs-seal && echo ehsbuild | sudo -S shutdown -P now"
  format               = "ova"
  headless             = true
  guest_additions_mode = "disable"
  vboxmanage = [
    ["modifyvm", "{{ .Name }}", "--nic1", "nat"],                         # WAN
    ["modifyvm", "{{ .Name }}", "--nic2", "intnet", "--intnet2", "hotspot"], # hotspot / LAN
    ["modifyvm", "{{ .Name }}", "--nictype1", "virtio", "--nictype2", "virtio"],
  ]
  export_opts = ["--manifest", "--vsys", "0", "--product", "EasyHotSpot",
                 "--description", "Hotspot, network management & monitoring appliance. Console: menu on screen. Web: http://<ip>/",
                 "--version", var.version]
}

source "qemu" "ehs" {
  vm_name          = "${local.name}.qcow2"
  iso_url          = var.iso_url
  iso_checksum     = var.iso_checksum
  cpus             = var.cpus
  memory           = var.memory
  disk_size        = "${var.disk_mb}M"
  format           = "qcow2"
  accelerator      = "kvm"
  http_directory   = "http"
  boot_wait        = "5s"
  boot_command     = local.boot
  ssh_username     = "ehsbuild"
  ssh_password     = "ehsbuild"
  ssh_timeout      = "60m"
  shutdown_command = "echo ehsbuild | sudo -S /usr/local/sbin/ehs-seal && echo ehsbuild | sudo -S shutdown -P now"
  headless         = true
  output_directory = "output-qemu"
}

build {
  sources = ["source.virtualbox-iso.ehs", "source.qemu.ehs"]

  provisioner "shell" {
    inline = ["mkdir -p /tmp/easyhotspot"]
  }
  provisioner "file" {
    source      = "../../"
    destination = "/tmp/easyhotspot"
  }
  provisioner "shell" {
    execute_command = "echo ehsbuild | sudo -S -E bash '{{ .Path }}'"
    environment_vars = ["EHS_ADMIN_PASSWORD=easyhotspot"]
    inline = [
      "cd /tmp/easyhotspot && ./install.sh --unattended",
      "install -m 0755 /tmp/easyhotspot/packaging/ova/ehs-seal.sh /usr/local/sbin/ehs-seal",
      "install -m 0755 /tmp/easyhotspot/packaging/ova/ehs-firstboot.sh /usr/local/sbin/ehs-firstboot",
      "install -m 0644 /tmp/easyhotspot/packaging/ova/ehs-firstboot.service /etc/systemd/system/",
      "systemctl enable ehs-firstboot.service",
    ]
  }

  post-processor "shell-local" {
    only   = ["qemu.ehs"]
    inline = ["qemu-img convert -O vmdk -o subformat=streamOptimized output-qemu/${local.name}.qcow2 output-qemu/disk.vmdk && ./make-ova.sh output-qemu/disk.vmdk ${var.version} output-qemu/${local.name}.qcow2"]
  }
}
