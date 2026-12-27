import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import homeassistant.const
from custom_components.curtain4_local import async_setup_entry, async_unload_entry
from custom_components.curtain4_local import cover, config_flow
from custom_components.curtain4_local.driver import (
    State, service_matches, parse_state, position_frame, CurtainDriver,
    STOP, HOME, ADVANCED, STATUS,
)
from custom_components.curtain4_local.vendor.crypto import Session, SESSION_REQUEST
from custom_components.curtain4_local.vendor.errors import OperationError
from custom_components.curtain4_local.const import DOMAIN

UUID="0000fd3d-0000-1000-8000-00805f9b34fb"
MAC="AB:CD:EF:00:11:22"
KEY="00"*16

def adv(pos=42, moving=False, calibrated=True, chain=1, pairing=False):
    mfr=bytearray(13)
    mfr[7]=int(calibrated)
    mfr[8]=(100-pos) | (128 if moving else 0)
    mfr[9]=chain
    mfr[12]=64
    return {UUID:bytes.fromhex("002000")+bytes([int(pairing)])+bytes.fromhex("10c8e0")}, {2409:bytes(mfr)}

def test_version_and_import():
    assert homeassistant.const.__version__=="2025.12.2"
    assert DOMAIN!="switchbot"

@pytest.mark.parametrize("p", [0,50,100])
def test_position_reverse(p):
    assert position_frame(p)==bytes.fromhex("570f45010401ff")+bytes([100-p])

@pytest.mark.parametrize("p", [-1,101,12.5,True])
def test_invalid_position(p):
    with pytest.raises(ValueError):
        position_frame(p)

def test_parser_and_identity():
    s,m=adv(moving=True,pairing=True)
    assert service_matches(s)
    assert parse_state(s,m)==State(42,True,True,1)
    assert parse_state({},m) is None
    assert parse_state({},m,known_device=True)==State(42,True,True,1)
    assert parse_state({UUID:b"\x7b"},m,known_device=True) is None
    assert parse_state(s,{2409:b"\x00"}) is None
    s,m=adv(chain=2)
    assert parse_state(s,m).chain_length==2

class FakeConnection:
    def __init__(self, _):
        self.lock=asyncio.Lock()
        self.generation=1
        self.ensure_connected=AsyncMock()
        self.exchange=AsyncMock()
        self.disconnect=AsyncMock()

@pytest.mark.asyncio
async def test_verified_firmware06_home_reply_is_read_only():
    # 0x81 extended status layout: reply offset 10 is the position.
    d=CurtainDriver(MagicMock(),"01",KEY)
    d._conn=FakeConnection(None)
    fake=MagicMock()
    fake.encrypt.return_value=(b"\x01\x02",b"cipher")
    fake.decrypt.return_value=bytes([0,0x21,64,0,6,0,0,0,0,42,0,0,0,0,0,0])[0:16]
    d._conn.exchange.side_effect=[b"handshake",b"\x81\0\0\0"+b"encrypted"]
    with patch.object(Session,"from_reply",return_value=fake):
        await d.verify_key()
    assert d._conn.exchange.await_args_list[0].args[0]==SESSION_REQUEST+b"\x01"
    fake.encrypt.assert_called_once_with(HOME[1:])
    assert d._conn.exchange.await_count==2

@pytest.mark.asyncio
async def test_position_and_stop_no_optimistic_retry():
    d=CurtainDriver(MagicMock(),"01",KEY)
    d._conn=FakeConnection(None)
    fake=MagicMock()
    fake.encrypt.return_value=(b"\x00\x00",b"encrypted")
    fake.decrypt.return_value=b""
    d._conn.exchange.side_effect=[b"handshake",b"\x01",b"\x01",TimeoutError()]
    with patch.object(Session,"from_reply",return_value=fake):
        await d.send_position(50)
        await d.stop()
        with pytest.raises(TimeoutError):
            await d.send_position(100)
    assert fake.encrypt.call_args_list[0].args[0]==position_frame(50)[1:]
    assert fake.encrypt.call_args_list[1].args[0]==STOP[1:]
    assert d._conn.exchange.await_count==4
    assert d._session is None

@pytest.mark.asyncio
async def test_status_fallback():
    driver=CurtainDriver(MagicMock(),"01",KEY)
    driver._request_locked=AsyncMock(side_effect=[b"\x07",bytes([1,60,0,6,0]),bytes([1,0,0,0,40,0,0])])
    await driver.verify_key()
    assert [a.args[0] for a in driver._request_locked.await_args_list]==[HOME,ADVANCED,STATUS]
    driver._request_locked=AsyncMock(side_effect=[b"\x07",b"\x07",b"\x07"])
    with pytest.raises(OperationError):
        await driver.verify_key()

@pytest.mark.asyncio
async def test_config_excludes_group_and_wrong_model():
    flow=config_flow.CurtainConfigFlow()
    flow.hass=MagicMock()
    s,m=adv(chain=2)
    with patch.object(config_flow.bluetooth,"async_discovered_service_info",return_value=[
        SimpleNamespace(address=MAC, service_data=s,manufacturer_data=m)]):
        result=await flow.async_step_user()
    assert result["reason"]=="grouped"

@pytest.mark.asyncio
async def test_config_failed_validation_never_creates_entry():
    flow=config_flow.CurtainConfigFlow()
    flow.hass=MagicMock()
    flow._address=MAC
    flow._name="test"
    assert await flow._finish("bad","bad")=="invalid_key"

@pytest.mark.asyncio
async def test_cover_real_advertisement_and_command():
    from custom_components.curtain4_local.controller import Controller
    from custom_components.curtain4_local import controller
    c=Controller(MagicMock(),SimpleNamespace(data={
        "address":MAC,"key_id":"01","encryption_key":KEY},title="test"))
    e=cover.CurtainCover(c,"master")
    e.async_write_ha_state=MagicMock()
    c.subscribe(e._update)
    c.driver=MagicMock()
    c.driver.send_position=AsyncMock()
    c.driver.stop=AsyncMock()
    s,m=adv(pos=20)
    c.advertisement(SimpleNamespace(address=MAC,service_data=s,manufacturer_data=m),None)
    assert e.current_cover_position==20 and e.available
    with patch.object(controller.bluetooth,"async_ble_device_from_address",return_value=MagicMock()):
        await e.async_set_cover_position(position=50)
    c.driver.send_position.assert_awaited_once_with(50,role="master",speed="default")
    assert e.current_cover_position==20
    s,m=adv(pos=50)
    c.advertisement(SimpleNamespace(address=MAC,service_data=s,manufacturer_data=m),None)
    assert e.current_cover_position==50
    c.unavailable(None)
    assert not e.available

@pytest.mark.asyncio
async def test_setup_only_own_platforms_and_cleanup():
    from custom_components import curtain4_local
    hass=SimpleNamespace(config_entries=SimpleNamespace(async_forward_entry_setups=AsyncMock(),
        async_unload_platforms=AsyncMock(return_value=True)))
    entry=MagicMock()
    c=MagicMock()
    c.close=AsyncMock()
    with patch.object(curtain4_local,"Controller",return_value=c):
        assert await async_setup_entry(hass,entry)
        c.start.assert_called_once()
        hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(entry,["cover","select"])
        assert await async_unload_entry(hass,entry)
        c.close.assert_awaited_once()

def test_key_checks_exact_hex():
    from custom_components.curtain4_local.vendor.crypto import check_key
    assert check_key("AB","00"*16)==(171,b"\x00"*16)
    for kid,key in [("+1","00"*16),("01","00 "*10+"00"),("01","0"*31),("01","z"*32)]:
        with pytest.raises(ValueError):
            check_key(kid,key)

def test_real_crypto_ctr_roundtrip():
    from custom_components.curtain4_local.vendor.crypto import Session,AesMode
    ss=Session(bytes.fromhex("00"*16),AesMode.CTR,bytes.fromhex("11"*16))
    header,ct=ss.encrypt(b"\x0f\x45")
    assert header==b"\x11\x11"
    assert ss.decrypt(ct)==b"\x0f\x45"

from custom_components.curtain4_local.driver import CHAIN,GROUP_STOP,read_pair_addresses

SLAVE="AB:CD:EF:00:11:23"
def group_adv(pos=42, master=False):
    s,m=adv(pos=pos,chain=2)
    raw=bytearray(m[2409])
    if master: raw[7]|=2
    return s,{2409:bytes(raw)}

def chain_reply(master=MAC,slave=SLAVE):
    return b"\x01\x02"+bytes.fromhex(master.replace(":",""))+bytes.fromhex(slave.replace(":",""))

def test_group_frame_both_positions_and_stop():
    assert position_frame(50,paired=True)==bytes.fromhex("570f45010403ff32ff32")
    assert GROUP_STOP==bytes.fromhex("570f45010003")
    assert position_frame(0,paired=True)==bytes.fromhex("570f45010403ff64ff64")
    assert position_frame(100,paired=True)==bytes.fromhex("570f45010403ff00ff00")

def test_identify_master_and_secondary():
    s,m=group_adv(master=True)
    assert parse_state(s,m)==State(42,False,True,2,True)
    assert read_pair_addresses(chain_reply(),MAC)==SLAVE
    for bad in [b"\x01\x01",chain_reply(master=SLAVE,slave=MAC),chain_reply(slave=MAC),chain_reply(slave="00:00:00:00:00:00")]:
        with pytest.raises(OperationError):
            read_pair_addresses(bad,MAC)

@pytest.mark.asyncio
async def test_group_revalidates_chain_then_sends_only_one_master_frame():
    d=CurtainDriver(MagicMock(),"01",KEY)
    d._request_locked=AsyncMock(side_effect=[chain_reply(),b"\x01",b"\x01"])
    await d.send_position(50,master_address=MAC,slave_address=SLAVE)
    await d.stop(paired=True)
    assert [a.args[0] for a in d._request_locked.await_args_list]==[
        CHAIN,position_frame(50,paired=True),GROUP_STOP]

@pytest.mark.asyncio
async def test_wrong_chain_never_sends_motion():
    d=CurtainDriver(MagicMock(),"01",KEY)
    d._request_locked=AsyncMock(return_value=chain_reply(slave="AB:CD:EF:00:11:24"))
    with pytest.raises(OperationError):
        await d.send_position(50,master_address=MAC,slave_address=SLAVE)
    d._request_locked.assert_awaited_once_with(CHAIN)

@pytest.mark.asyncio
async def test_pair_setup_reads_only_and_requires_matching_secondary():
    flow=config_flow.CurtainConfigFlow()
    flow.hass=MagicMock()
    flow._address=MAC
    flow._name="pair"
    flow.async_create_entry=MagicMock(return_value={"type":"create_entry"})
    a,b=group_adv(master=True)
    c,d=group_adv(master=False)
    master=SimpleNamespace(address=MAC,service_data=a,manufacturer_data=b)
    slave=SimpleNamespace(address=SLAVE,service_data=c,manufacturer_data=d)
    driver=MagicMock()
    driver.verify_key=AsyncMock()
    driver.read_pair=AsyncMock(return_value=SLAVE)
    driver.close_connection=AsyncMock()
    with patch.object(config_flow.bluetooth,"async_last_service_info",side_effect=[master,slave]),patch.object(config_flow.bluetooth,"async_ble_device_from_address",return_value=MagicMock()),patch.object(config_flow,"CurtainDriver",return_value=driver):
        assert await flow._finish("01",KEY)=={"type":"create_entry"}
    assert flow.async_create_entry.call_args.kwargs["data"]["slave_address"]==SLAVE
    driver.verify_key.assert_awaited_once()
    assert driver.read_pair.await_count == 2
    assert all(call.args == (MAC,) for call in driver.read_pair.await_args_list)
    driver.send_position.assert_not_called()
    with patch.object(config_flow.bluetooth,"async_last_service_info",side_effect=[master,None]),patch.object(config_flow.bluetooth,"async_ble_device_from_address",return_value=MagicMock()),patch.object(config_flow,"CurtainDriver",return_value=driver):
        assert await flow._finish("01",KEY)=="pair_unconfirmed"

@pytest.mark.asyncio
async def test_pair_reports_both_positions_no_motion_on_slave_loss():
    from custom_components.curtain4_local import controller
    c=controller.Controller(MagicMock(),SimpleNamespace(data={
        "address":MAC,"key_id":"01","encryption_key":KEY,"slave_address":SLAVE},title="pair"))
    views=[cover.CurtainCover(c,role) for role in c.roles]
    for e in views:
        e.async_write_ha_state=MagicMock()
        c.subscribe(e._update)
    both,primary,second=views
    c.driver=MagicMock()
    c.driver.send_position=AsyncMock()
    c.driver.stop=AsyncMock()
    a,b=group_adv(pos=40,master=True)
    d,f=group_adv(pos=60,master=False)
    master=SimpleNamespace(address=MAC,service_data=a,manufacturer_data=b)
    slave=SimpleNamespace(address=SLAVE,service_data=d,manufacturer_data=f)
    c.advertisement(master,None)
    assert not both.available and both.current_cover_position is None
    c.advertisement(slave,None)
    assert both.available and both.current_cover_position==50
    assert primary.current_cover_position==40 and second.current_cover_position==60
    assert both.extra_state_attributes["position_difference"]==20
    with patch.object(controller.bluetooth,"async_ble_device_from_address",return_value=MagicMock()):
        await both.async_set_cover_position(position=75)
        c.driver.send_position.assert_awaited_once_with(75,master_address=MAC,slave_address=SLAVE,role="both",speed="default")
        assert both.current_cover_position==50
        c.unavailable(slave)
        assert not both.available
        from homeassistant.exceptions import HomeAssistantError
        with pytest.raises(HomeAssistantError):
            await both.async_set_cover_position(position=80)
        await both.async_stop_cover()
        c.driver.stop.assert_awaited_once_with(paired=True,role="both")

@pytest.mark.parametrize("role, speed, expected",[
 ("master","standard","570f450104010032"),
 ("secondary","quietdrift","570f450104020132"),
 ("both","silent","570f4501040302320232"),
 ("secondary","default","570f45010402ff32"),
])
def test_role_and_speed_frames(role,speed,expected):
    assert position_frame(50,paired=True,role=role,speed=speed)==bytes.fromhex(expected)

def test_stop_roles():
    from custom_components.curtain4_local.driver import stop_frame
    assert stop_frame(paired=True,role="master")==bytes.fromhex("570f45010001")
    assert stop_frame(paired=True,role="secondary")==bytes.fromhex("570f45010002")
    assert stop_frame(paired=True,role="both")==GROUP_STOP
    with pytest.raises(ValueError):
        stop_frame(role="secondary")

def test_reject_invalid_speed_or_role():
    with pytest.raises(ValueError):
        position_frame(50,paired=True,role="left")
    with pytest.raises(ValueError):
        position_frame(50,speed="turbo")
    with pytest.raises(ValueError):
        position_frame(50,role="secondary")

@pytest.mark.asyncio
async def test_speed_select_and_independent_move_share_one_driver():
    from custom_components.curtain4_local import controller,select
    c=controller.Controller(MagicMock(),SimpleNamespace(data={
        "address":MAC,"key_id":"01","encryption_key":KEY,"slave_address":SLAVE},title="pair"))
    c.driver=MagicMock()
    c.driver.send_position=AsyncMock()
    c.driver.stop=AsyncMock()
    a,b=group_adv(pos=40,master=True)
    d,f=group_adv(pos=60,master=False)
    c.advertisement(SimpleNamespace(address=MAC,service_data=a,manufacturer_data=b),None)
    c.advertisement(SimpleNamespace(address=SLAVE,service_data=d,manufacturer_data=f),None)
    e=cover.CurtainCover(c,"secondary")
    s=select.CurtainSpeed(c,"secondary")
    s.async_write_ha_state=MagicMock()
    c.subscribe(s._update)
    await s.async_select_option("quietdrift")
    assert s.current_option=="quietdrift" and c.speeds["both"]=="default"
    c.driver.send_position.assert_not_called()
    with patch.object(controller.bluetooth,"async_ble_device_from_address",return_value=MagicMock()):
        await e.async_set_cover_position(position=50)
        c.driver.send_position.assert_awaited_once_with(50,master_address=MAC,slave_address=SLAVE,role="secondary",speed="quietdrift")
        await e.async_move_with_speed(70,"silent")
        c.driver.send_position.assert_awaited_with(70,master_address=MAC,slave_address=SLAVE,role="secondary",speed="silent")
        assert c.speeds["secondary"]=="quietdrift"

@pytest.mark.asyncio
async def test_explicit_speed_service_requires_exactly_one_target():
    from custom_components.curtain4_local import _move_service
    from homeassistant.exceptions import HomeAssistantError
    entity=SimpleNamespace(entity_id="cover.curtain",async_move_with_speed=AsyncMock())
    await _move_service(entity,SimpleNamespace(data={"entity_id":["cover.curtain"],"position":50,"speed":"standard"}))
    entity.async_move_with_speed.assert_awaited_once_with(50,"standard")
    for data in ({},{"entity_id":["cover.curtain","cover.other"]},{"entity_id":"cover.curtain","area_id":"all"}):
        with pytest.raises(HomeAssistantError):
            await _move_service(entity,SimpleNamespace(data=data))
    assert entity.async_move_with_speed.await_count==1

@pytest.mark.asyncio
async def test_driver_explicit_secondary_move_and_stop():
    d=CurtainDriver(MagicMock(),"01",KEY)
    d._request_locked=AsyncMock(side_effect=[chain_reply(),b"",b""])
    await d.send_position(30,master_address=MAC,slave_address=SLAVE,role="secondary",speed="quietdrift")
    await d.stop(paired=True,role="secondary")
    assert [a.args[0] for a in d._request_locked.await_args_list]==[
        CHAIN,bytes.fromhex("570f450104020146"),bytes.fromhex("570f45010002")]

@pytest.mark.asyncio
async def test_register_native_platform_entity_service():
    from custom_components import curtain4_local
    with patch.object(curtain4_local.service,"async_register_platform_entity_service") as register:
        assert await curtain4_local.async_setup(MagicMock(),{})
    args,kwargs=register.call_args
    assert args[1:]==("curtain4_local","move")
    assert kwargs["entity_domain"]=="cover"
    assert kwargs["func"] is curtain4_local._move_service

@pytest.mark.asyncio
@pytest.mark.parametrize('stage,expected', [('gatt_connect','gatt_failed'),('session_handshake','session_failed'),('home_status','cannot_connect'),('paired_chain','chain_read_failed')])
async def test_setup_diagnostic_is_sanitized_and_fail_closed(stage, expected, caplog):
    flow=config_flow.CurtainConfigFlow()
    flow.hass=MagicMock()
    flow._address=MAC
    flow._name='pair'
    flow.async_create_entry=MagicMock()
    a,b=group_adv(master=True)
    master=SimpleNamespace(address=MAC,service_data=a,manufacturer_data=b)
    driver=MagicMock()
    driver.diagnostic_stage=stage
    driver.diagnostic_reply='status=0x81,length=17'
    driver.verify_key=AsyncMock(side_effect=RuntimeError('PRIVATE_SECRET_NOT_FOR_LOG') if stage!='paired_chain' else None)
    driver.read_pair=AsyncMock(side_effect=RuntimeError('PRIVATE_SECRET_NOT_FOR_LOG'))
    driver.close_connection=AsyncMock()
    with patch.object(config_flow.bluetooth,'async_last_service_info',return_value=master),patch.object(config_flow.bluetooth,'async_ble_device_from_address',return_value=MagicMock()),patch.object(config_flow,'CurtainDriver',return_value=driver):
        assert await flow._finish('01',KEY)==expected
    assert f'stage={stage}' in caplog.text
    assert 'PRIVATE_SECRET_NOT_FOR_LOG' not in caplog.text
    assert KEY not in caplog.text
    flow.async_create_entry.assert_not_called()
    driver.send_position.assert_not_called()
    driver.close_connection.assert_awaited_once()


def test_chain_layout_reserved_and_reversed_master_echo():
    from custom_components.curtain4_local.driver import chain_shape
    m=bytes.fromhex(MAC.replace(":", "")); s=bytes.fromhex(SLAVE.replace(":", ""))
    for first in (bytes(6), bytes([255])*6, bytes.fromhex("112233445566")):
        assert read_pair_addresses(b"\x01\x02"+first+s, MAC)==SLAVE
    assert read_pair_addresses(b"\x01\x02"+m[::-1]+s[::-1], MAC)==SLAVE
    shape=chain_shape(b"\x01\x02"+m[::-1]+s[::-1],MAC)
    assert shape=="role=2,first=master_reversed,second=distinct"
    for frame in (b"\x01\x01"+m+s,b"\x01\x02"+s+m,b"\x01\x02"+bytes(6)+m):
        with pytest.raises(OperationError): read_pair_addresses(frame,MAC)

@pytest.mark.asyncio
async def test_chain_length_one_secondary_requires_exact_live_advertisement_and_stable_pair():
    flow=config_flow.CurtainConfigFlow(); flow.hass=MagicMock();flow._address=MAC;flow._name="pair"
    flow.async_create_entry=MagicMock(return_value={"type":"create_entry"})
    a,b=group_adv(master=True); c,d=adv(chain=1)
    master=SimpleNamespace(address=MAC,service_data=a,manufacturer_data=b)
    slave=SimpleNamespace(address=SLAVE,service_data=c,manufacturer_data=d)
    driver=MagicMock();driver.verify_key=AsyncMock();driver.close_connection=AsyncMock()
    driver.read_pair=AsyncMock(side_effect=[SLAVE, SLAVE])
    with patch.object(config_flow.bluetooth,"async_last_service_info",side_effect=[master,slave]),patch.object(config_flow.bluetooth,"async_ble_device_from_address",return_value=MagicMock()),patch.object(config_flow,"CurtainDriver",return_value=driver):
        assert await flow._finish("01",KEY)=={"type":"create_entry"}
    driver.read_pair=AsyncMock(side_effect=[SLAVE, "AB:CD:EF:00:11:24"])
    flow.async_create_entry.reset_mock()
    with patch.object(config_flow.bluetooth,"async_last_service_info",side_effect=[master,slave]),patch.object(config_flow.bluetooth,"async_ble_device_from_address",return_value=MagicMock()),patch.object(config_flow,"CurtainDriver",return_value=driver):
        assert await flow._finish("01",KEY)=="pair_unconfirmed"
    flow.async_create_entry.assert_not_called();driver.send_position.assert_not_called()
