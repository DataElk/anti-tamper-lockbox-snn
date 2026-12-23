#pragma once

// optional wifi demo presence just means the phone is joined to the desk ap
#ifdef LOCKBOX_PHONE
#include "phone_key.local.h"
#include <esp_http_server.h>

static std::atomic<bool> phoneReady{false}, phoneAssigned{false}, phoneHere{false};

static void phoneEvent(arduino_event_id_t event) {
  if (event == ARDUINO_EVENT_WIFI_AP_STAIPASSIGNED) {
    if (phoneReady) phoneAssigned = true;
  } else if (event == ARDUINO_EVENT_WIFI_AP_STADISCONNECTED ||
             event == ARDUINO_EVENT_WIFI_AP_STACONNECTED ||
             event == ARDUINO_EVENT_WIFI_AP_STOP) {
    phoneAssigned = false;
    phoneHere = false;
    if (event == ARDUINO_EVENT_WIFI_AP_STOP) phoneReady = false;
  }
}

static bool ownerPresent() {
  return phoneReady && phoneAssigned && phoneHere;
}

static void pollPhone(uint32_t now) {
  static uint32_t last;
  if (now-last < 100) return;
  last = now;
  phoneHere = phoneReady && phoneAssigned && WiFi.softAPgetStationNum() == 1;
}

static esp_err_t phonePage(httpd_req_t *req) {
  httpd_resp_set_hdr(req,"Cache-Control","no-store");
  if (!strcmp(req->uri,"/state")) {
    httpd_resp_set_type(req,"application/json");
    return httpd_resp_sendstr(req,ownerPresent()?"{\"present\":true}":"{\"present\":false}");
  }
  httpd_resp_set_type(req,"text/html; charset=utf-8");
  return httpd_resp_sendstr(req,R"HTML(<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Lockbox</title>
<style>body{background:#171717;color:#d6dae0;margin:10vh 8%;font:17px/1.5 system-ui}
header{border-bottom:1px solid #404040;padding-bottom:18px}h1{font-size:36px;line-height:1.1}
p{color:#b3bac4}b{color:#d49b4b}small{color:#999}</style>
<header>Lockbox / Desk receiver</header><h1 id=title>Checking connection…</h1>
<b id=detail></b><p>Disconnect from Lockbox-Desk to rearm. Confirm Armed on the workstation before testing.</p>
<small>Local Wi-Fi demo · Presence is based on your connection to the desk.</small>
<script>
const titleEl=document.querySelector('h1'),detail=document.querySelector('b');
async function refresh(){
try{const r=await fetch('/state',{cache:'no-store',signal:AbortSignal.timeout(2000)});
const s=await r.json();titleEl.textContent=s.present?'Disarmed':'Armed';
detail.textContent=s.present?'Phone connected · Alerts paused':'Alerts enabled';}
catch{titleEl.textContent='Connection lost';detail.textContent='Check the desk for the current state';}
setTimeout(refresh,1100)}
refresh()</script></html>)HTML");
}

static void startPhone() {
  if (!WiFi.softAP("Lockbox-Desk",kPhonePassword,kChannel,false,1)) return;
  wifi_config_t cfg = {};
  if (esp_wifi_get_config(WIFI_IF_AP,&cfg)!=ESP_OK ||
      cfg.ap.authmode!=WIFI_AUTH_WPA2_PSK || cfg.ap.max_connection!=1 ||
      esp_wifi_set_inactive_time(WIFI_IF_AP,10)!=ESP_OK) {
    WiFi.softAPdisconnect(true);
    return;
  }
  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  config.max_open_sockets = 3;
  config.lru_purge_enable = true;
  httpd_handle_t server = nullptr;
  if (httpd_start(&server,&config)!=ESP_OK) return;
  httpd_uri_t page = {};
  page.method = HTTP_GET;
  page.handler = phonePage;
  page.uri = "/";
  if (httpd_register_uri_handler(server,&page)!=ESP_OK) return;
  page.uri = "/state";
  if (httpd_register_uri_handler(server,&page)!=ESP_OK) return;
  phoneReady = true;
}
#else
static constexpr bool ownerPresent() {return false;}
#endif
