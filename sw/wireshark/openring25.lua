-- SPDX-License-Identifier: MIT
-- Shows recordings of or25_sniff in Wireshark, specs/host_driver.md section 10.
--
-- Copy this file into the folder "Personal Lua Plugins" (Help > About Wireshark > Folders), or:
--     wireshark -X lua_script:openring25.lua ring.pcap
--
-- Filters, for example:  or25.source == 0x0100     or25.msg.fblock == 0x22     or25.crc_ok == 0

local FORMAT = 1
local FRAME, BLOCK = 1, 2
local LOWEST_VALID_BD = 6

local kinds = { [FRAME] = "Frame", [BLOCK] = "Control block" }
local preambles = { [0] = "Unknown", [1] = "Block", [2] = "Frame", [3] = "Alternative" }

-- specs/control_channel.md section 4
local types = {
    [0] = "Normal", [1] = "Remote read", [2] = "Remote write", [3] = "Resource allocate",
    [4] = "Resource deallocate", [5] = "Remote get source",
}
local segments = { [1] = "first segment", [2] = "middle segment", [3] = "last segment" }
local telegrams = { [0] = "Single message", [1] = "First segment", [2] = "Middle segment", [3] = "Last segment" }

local or25 = Proto("or25", "OpenRing25")
local f = or25.fields

f.format = ProtoField.uint8("or25.format", "Format of the recording")
f.kind = ProtoField.uint8("or25.kind", "Record", base.DEC, kinds)
f.parts = ProtoField.uint8("or25.parts", "Recorded parts", base.HEX)
f.has_streaming = ProtoField.bool("or25.parts.streaming", "Streaming bytes", 8, nil, 0x01)
f.has_packet = ProtoField.bool("or25.parts.packet", "Packet bytes", 8, nil, 0x02)
f.has_control = ProtoField.bool("or25.parts.control", "Control bytes", 8, nil, 0x04)

f.words = ProtoField.uint32("or25.words", "Words that follow", base.DEC, nil, 0xF8000000)
f.line_code_ok = ProtoField.bool("or25.line_code_ok", "Line code is right", 32, nil, 0x04000000)
f.parity_ok = ProtoField.bool("or25.parity_ok", "Parity is right", 32, nil, 0x02000000)
f.preamble = ProtoField.uint32("or25.preamble", "Preamble", base.DEC, preambles, 0x00C00000)
f.bd = ProtoField.uint32("or25.bd", "Boundary descriptor", base.DEC, nil, 0x000F0000)
f.status = ProtoField.uint32("or25.status", "Status field", base.HEX, nil, 0x0000FE00)
f.sequence = ProtoField.uint32("or25.sequence", "Sequence number", base.DEC, nil, 0x000000FF)
f.control = ProtoField.bytes("or25.control", "Control bytes")
f.streaming = ProtoField.bytes("or25.streaming", "Streaming bytes")
f.packet = ProtoField.bytes("or25.packet", "Packet bytes")
f.unsplit = ProtoField.bytes("or25.unsplit", "Bytes 1 to 60, ring not closed")

f.crc_ok = ProtoField.bool("or25.crc_ok", "CRC is right", 32, nil, 0x04000000)
f.block_sequence = ProtoField.uint32("or25.block_sequence", "Sequence number", base.DEC, nil, 0x03FF0000)
f.frame_errors = ProtoField.uint32("or25.frame_errors", "Frames with errors, bit by bit", base.HEX, nil, 0x0000FFFF)
f.arbitration = ProtoField.bytes("or25.arbitration", "Arbitration")
f.target = ProtoField.uint16("or25.target", "Target address", base.HEX)
f.source = ProtoField.uint16("or25.source", "Source address", base.HEX)
f.address = ProtoField.uint16("or25.address", "Source or target address", base.HEX)
f.type = ProtoField.uint8("or25.type", "Message type", base.HEX, types)
f.data = ProtoField.bytes("or25.data", "Data")
f.crc = ProtoField.uint16("or25.crc", "CRC", base.HEX)
f.ack = ProtoField.uint16("or25.ack", "Acknowledgement", base.HEX)
f.reserved = ProtoField.bytes("or25.reserved", "Reserved")

f.fblock = ProtoField.uint8("or25.msg.fblock", "FBlockID", base.HEX)
f.inst = ProtoField.uint8("or25.msg.inst", "InstID", base.HEX)
f.fkt = ProtoField.uint16("or25.msg.fkt", "FktID", base.HEX, nil, 0xFFF0)
f.op = ProtoField.uint16("or25.msg.op", "OPType", base.HEX, nil, 0x000F)
f.tel_id = ProtoField.uint8("or25.msg.tel_id", "TelID", base.DEC, telegrams, 0xF0)
f.tel_len = ProtoField.uint8("or25.msg.tel_len", "TelLen", base.DEC, nil, 0x0F)
f.parameters = ProtoField.bytes("or25.msg.parameters", "Parameters")
f.unused = ProtoField.bytes("or25.msg.unused", "Bytes after the parameters")

local e = {
    format = ProtoExpert.new("or25.error.format", "Not a recording that this script knows",
        expert.group.MALFORMED, expert.severity.ERROR),
    line_code = ProtoExpert.new("or25.error.line_code", "Line code error, the content is unknown",
        expert.group.CHECKSUM, expert.severity.ERROR),
    parity = ProtoExpert.new("or25.error.parity", "Parity error, any bit can be wrong",
        expert.group.CHECKSUM, expert.severity.ERROR),
    frames = ProtoExpert.new("or25.error.frames", "Errors in the frames of this block",
        expert.group.CHECKSUM, expert.severity.ERROR),
    crc = ProtoExpert.new("or25.error.crc", "Wrong CRC. Its parameters are assumed, see specs/control_channel.md",
        expert.group.CHECKSUM, expert.severity.WARN),
    tel_len = ProtoExpert.new("or25.error.tel_len", "TelLen is larger than 12",
        expert.group.PROTOCOL, expert.severity.WARN),
}
or25.experts = e

-- specs/control_channel.md section 7
local function address_text(address)
    if address >= 0x0100 and address <= 0x013F then
        return string.format("0x%04X (position %d)", address, address - 0x0100)
    elseif address >= 0x0400 and address <= 0x043F then
        return string.format("0x%04X (position %d)", address, address - 0x0400)
    elseif address == 0x03C8 then
        return "0x03C8 (blocking broadcast)"
    elseif address == 0x03FF then
        return "0x03FF (unblocking broadcast)"
    elseif address >= 0x0300 and address <= 0x03FE then
        return string.format("0x%04X (group)", address)
    end
    return string.format("0x%04X", address)
end

local function show_frame(record, parts, pinfo, tree)
    local header = record(0, 4)
    local line_code_ok, parity_ok = header:bitfield(5, 1) == 1, header:bitfield(6, 1) == 1
    local bd = header:bitfield(12, 4)
    for _, field in ipairs({ f.words, f.preamble, f.bd, f.status, f.sequence }) do tree:add(field, header) end
    local line_code_item, parity_item = tree:add(f.line_code_ok, header), tree:add(f.parity_ok, header)
    local info = string.format("Frame %d", header:bitfield(24, 8))

    if line_code_ok then
        info = info .. string.format(", BD %d, status 0x%02X", bd, header:bitfield(16, 7))
        if header:bitfield(8, 2) ~= 2 then
            info = info .. ", preamble: " .. preambles[header:bitfield(8, 2)]:lower()
        end
        if not parity_ok then
            parity_item:add_proto_expert_info(e.parity)
            info = info .. " [parity error]"
        end
        local place = 4
        local function part(field, size)
            if size > 0 then tree:add(field, record(place, size)) end
            place = place + size
        end
        if parts:bitfield(5, 1) == 1 then
            part(f.control, 2)
            place = place + 2 -- it fills a word
        end
        local streaming, packet = parts:bitfield(7, 1) == 1, parts:bitfield(6, 1) == 1
        if bd < LOWEST_VALID_BD then
            if streaming or packet then part(f.unsplit, 60) end
        else
            if streaming then part(f.streaming, 4 * bd) end
            if packet then part(f.packet, 60 - 4 * bd) end
        end
    else
        line_code_item:add_proto_expert_info(e.line_code)
        info = info .. " [line code error]"
    end
    pinfo.cols.info:set(info)
end

-- The words that the header must announce
local function frame_words(header, parts)
    if header:bitfield(5, 1) == 0 then return 0 end
    local bd, words = header:bitfield(12, 4), parts:bitfield(5, 1)
    local streaming, packet = parts:bitfield(7, 1), parts:bitfield(6, 1)
    if bd < LOWEST_VALID_BD then return words + 15 * math.max(streaming, packet) end
    return words + streaming * bd + packet * (15 - bd)
end

local function show_normal_message(data, tree)
    tree:add(f.fblock, data(0, 1))
    tree:add(f.inst, data(1, 1))
    tree:add(f.fkt, data(2, 2))
    tree:add(f.op, data(2, 2))
    tree:add(f.tel_id, data(4, 1))
    local length_item = tree:add(f.tel_len, data(4, 1))
    local length = data(4, 1):bitfield(4, 4)
    if length > 12 then
        length_item:add_proto_expert_info(e.tel_len)
        length = 12
    end
    if length > 0 then tree:add(f.parameters, data(5, length)) end
    if length < 12 then tree:add(f.unused, data(5 + length, 12 - length)) end

    local text = string.format("FBlock 0x%02X.%d, Fkt 0x%03X, OP 0x%X", data(0, 1):uint(), data(1, 1):uint(),
        data(2, 2):bitfield(0, 12), data(2, 2):bitfield(12, 4))
    local segment = data(4, 1):bitfield(0, 4)
    if segment ~= 0 then text = text .. ", " .. (segments[segment] or "TelID " .. segment) end
    if length > 0 then text = text .. ": " .. tostring(data(5, length):bytes()) end
    return text
end

local function show_block(record, pinfo, tree)
    local header, block = record(0, 4), record(4, 32)
    tree:add(f.words, header)
    tree:add(f.block_sequence, header)
    local crc_item, errors_item = tree:add(f.crc_ok, header), tree:add(f.frame_errors, header)

    tree:add(f.arbitration, block(0, 4))
    local target, source, kind = block(4, 2):uint(), block(6, 2):uint(), block(8, 1):uint()
    tree:add(f.target, block(4, 2)):set_text("Target address: " .. address_text(target))
    tree:add(f.source, block(6, 2)):set_text("Source address: " .. address_text(source))
    tree:add(f.address, block(4, 2)):set_hidden(true)
    tree:add(f.address, block(6, 2)):set_hidden(true)
    tree:add(f.type, block(8, 1))
    local data_tree = tree:add(f.data, block(9, 17))
    local info
    if kind == 0 then
        info = show_normal_message(block(9, 17), data_tree)
    else
        info = types[kind] or string.format("Message type 0x%02X", kind)
    end
    tree:add(f.crc, block(26, 2))
    tree:add(f.ack, block(28, 2))
    tree:add(f.reserved, block(30, 2))

    if header:bitfield(5, 1) == 0 then
        crc_item:add_proto_expert_info(e.crc)
        info = info .. " [wrong CRC]"
    end
    if header:bitfield(16, 16) ~= 0 then
        errors_item:add_proto_expert_info(e.frames)
        info = info .. " [errors in frames]"
    end
    pinfo.cols.src:set(address_text(source))
    pinfo.cols.dst:set(address_text(target))
    pinfo.cols.info:set(info)
end

function or25.dissector(buffer, pinfo, root)
    pinfo.cols.protocol:set("OpenRing25")
    local tree = root:add(or25, buffer())
    local size = buffer:len()
    local kind = size >= 8 and buffer(1, 1):uint() or 0
    local parts = size >= 8 and buffer(2, 1)

    local words -- that must follow the header
    if size >= 8 and buffer(0, 1):uint() == FORMAT then
        if kind == FRAME then
            words = frame_words(buffer(4, 4), parts)
        elseif kind == BLOCK then
            words = 8
        end
    end
    if not words or size ~= 8 + 4 * words or buffer(4, 4):bitfield(0, 5) ~= words then
        tree:add_proto_expert_info(e.format)
        pinfo.cols.info:set("Unknown recording")
        return size
    end

    tree:append_text(", " .. kinds[kind]:lower())
    tree:add(f.format, buffer(0, 1))
    tree:add(f.kind, buffer(1, 1))
    if kind == FRAME then
        local parts_tree = tree:add(f.parts, parts)
        for _, field in ipairs({ f.has_streaming, f.has_packet, f.has_control }) do parts_tree:add(field, parts) end
        show_frame(buffer(4), parts, pinfo, tree)
    else
        show_block(buffer(4), pinfo, tree)
    end
    return size
end

DissectorTable.get("wtap_encap"):add(wtap.USER0, or25)
