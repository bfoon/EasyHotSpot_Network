#!/usr/bin/env bash
# streamOptimized VMDK + OVF 1.0 descriptor + manifest -> OVA for VirtualBox (also imports in VMware/Proxmox)
#   make-ova.sh <disk.vmdk> <version> <raw-or-qcow2 for capacity> [out-dir]
set -euo pipefail
VMDK="$1"; VER="${2:-1.0.0}"; SRCIMG="$3"; OUT="${4:-$PWD}"
NAME="EasyHotSpot-$VER"
WORK="$(mktemp -d)"
cp "$VMDK" "$WORK/$NAME-disk001.vmdk"
SIZE=$(stat -c %s "$WORK/$NAME-disk001.vmdk")
CAP=$(qemu-img info --output=json "$SRCIMG" | python3 -c 'import json,sys;print(json.load(sys.stdin)["virtual-size"])')
cat > "$WORK/$NAME.ovf" <<OVF
<?xml version="1.0"?>
<Envelope ovf:version="1.0" xml:lang="en-US" xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" xmlns:rasd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_ResourceAllocationSettingData" xmlns:vssd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_VirtualSystemSettingData" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:vbox="http://www.virtualbox.org/ovf/machine">
  <References>
    <File ovf:id="file1" ovf:href="$NAME-disk001.vmdk" ovf:size="$SIZE"/>
  </References>
  <DiskSection>
    <Info>List of the virtual disks used in the package</Info>
    <Disk ovf:capacity="$CAP" ovf:diskId="vmdisk1" ovf:fileRef="file1" ovf:format="http://www.vmware.com/interfaces/specifications/vmdk.html#streamOptimized"/>
  </DiskSection>
  <NetworkSection>
    <Info>Logical networks used in the package</Info>
    <Network ovf:name="Bridged"><Description>NIC 1 — WAN (internet / your office network)</Description></Network>
    <Network ovf:name="Internal"><Description>NIC 2 — hotspot side (bridge it to the NIC that goes to your access points)</Description></Network>
  </NetworkSection>
  <VirtualSystem ovf:id="$NAME">
    <Info>EasyHotSpot hotspot gateway appliance</Info>
    <ProductSection>
      <Info>Product</Info>
      <Product>EasyHotSpot</Product>
      <Vendor>Easy Solutions</Vendor>
      <Version>$VER</Version>
      <ProductUrl>http://&lt;appliance-ip&gt;/</ProductUrl>
    </ProductSection>
    <AnnotationSection>
      <Info>Notes</Info>
      <Annotation>EasyHotSpot $VER on Ubuntu 24.04 LTS. NIC1 = WAN (Bridged), NIC2 = hotspot. First boot takes 1-3 minutes. Web UI at the address shown on the console. Its first page asks for the key that stands there too.</Annotation>
    </AnnotationSection>
    <OperatingSystemSection ovf:id="94">
      <Info>The kind of installed guest operating system</Info>
      <Description>Ubuntu_64</Description>
      <vbox:OSType ovf:required="false">Ubuntu_64</vbox:OSType>
    </OperatingSystemSection>
    <VirtualHardwareSection>
      <Info>Virtual hardware requirements for a virtual machine</Info>
      <System>
        <vssd:ElementName>Virtual Hardware Family</vssd:ElementName>
        <vssd:InstanceID>0</vssd:InstanceID>
        <vssd:VirtualSystemIdentifier>$NAME</vssd:VirtualSystemIdentifier>
        <vssd:VirtualSystemType>virtualbox-2.2</vssd:VirtualSystemType>
      </System>
      <Item><rasd:Caption>2 virtual CPU</rasd:Caption><rasd:Description>Number of virtual CPUs</rasd:Description><rasd:ElementName>2 virtual CPU</rasd:ElementName><rasd:InstanceID>1</rasd:InstanceID><rasd:ResourceType>3</rasd:ResourceType><rasd:VirtualQuantity>2</rasd:VirtualQuantity></Item>
      <Item><rasd:AllocationUnits>MegaBytes</rasd:AllocationUnits><rasd:Caption>2048 MB of memory</rasd:Caption><rasd:Description>Memory Size</rasd:Description><rasd:ElementName>2048 MB of memory</rasd:ElementName><rasd:InstanceID>2</rasd:InstanceID><rasd:ResourceType>4</rasd:ResourceType><rasd:VirtualQuantity>2048</rasd:VirtualQuantity></Item>
      <Item><rasd:Address>0</rasd:Address><rasd:Caption>sataController0</rasd:Caption><rasd:Description>SATA Controller</rasd:Description><rasd:ElementName>sataController0</rasd:ElementName><rasd:InstanceID>3</rasd:InstanceID><rasd:ResourceSubType>AHCI</rasd:ResourceSubType><rasd:ResourceType>20</rasd:ResourceType></Item>
      <Item><rasd:AddressOnParent>0</rasd:AddressOnParent><rasd:Caption>disk1</rasd:Caption><rasd:Description>Disk Image</rasd:Description><rasd:ElementName>disk1</rasd:ElementName><rasd:HostResource>/disk/vmdisk1</rasd:HostResource><rasd:InstanceID>4</rasd:InstanceID><rasd:Parent>3</rasd:Parent><rasd:ResourceType>17</rasd:ResourceType></Item>
      <Item><rasd:AutomaticAllocation>true</rasd:AutomaticAllocation><rasd:Caption>Ethernet adapter on 'Bridged'</rasd:Caption><rasd:Connection>Bridged</rasd:Connection><rasd:ElementName>Ethernet adapter on 'Bridged'</rasd:ElementName><rasd:InstanceID>5</rasd:InstanceID><rasd:ResourceSubType>E1000</rasd:ResourceSubType><rasd:ResourceType>10</rasd:ResourceType></Item>
      <Item><rasd:AutomaticAllocation>true</rasd:AutomaticAllocation><rasd:Caption>Ethernet adapter on 'Internal'</rasd:Caption><rasd:Connection>Internal</rasd:Connection><rasd:ElementName>Ethernet adapter on 'Internal'</rasd:ElementName><rasd:InstanceID>6</rasd:InstanceID><rasd:ResourceSubType>E1000</rasd:ResourceSubType><rasd:ResourceType>10</rasd:ResourceType></Item>
    </VirtualHardwareSection>
  </VirtualSystem>
</Envelope>
OVF
(cd "$WORK" && for f in "$NAME.ovf" "$NAME-disk001.vmdk"; do echo "SHA256($f)= $(sha256sum "$f" | cut -d' ' -f1)"; done > "$NAME.mf")
tar --format=ustar -cf "$OUT/$NAME.ova" -C "$WORK" "$NAME.ovf" "$NAME.mf" "$NAME-disk001.vmdk"
rm -rf "$WORK"
echo "Built $OUT/$NAME.ova ($(du -h "$OUT/$NAME.ova" | cut -f1))"
