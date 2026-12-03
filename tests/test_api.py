"""Функциональные и интеграционные тесты REST API (сценарии трёх ролей)."""


# ---------- аутентификация (ФТ-1) ----------
def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_login_wrong_password(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "bad"})
    assert r.status_code == 401


def test_login_wrong_role(client):
    r = client.post("/api/auth/login", json={"username": "passenger", "password": "passenger", "role": "admin"})
    assert r.status_code == 403


def test_login_empty_fields_validation(client):
    r = client.post("/api/auth/login", json={"username": "", "password": ""})
    assert r.status_code == 422
    assert r.json()["detail"] == "Некорректные входные данные"


def test_protected_requires_token(client):
    assert client.get("/api/dispatcher/summary").status_code == 401
    r = client.get("/api/dispatcher/summary", headers={"Authorization": "Bearer forged.token"})
    assert r.status_code == 401


def test_role_separation(client, passenger, dispatcher):
    assert client.get("/api/dispatcher/summary", headers=passenger).status_code == 403
    assert client.get("/api/admin/buses", headers=dispatcher).status_code == 403


# ---------- пассажир (ФТ-2) ----------
def test_stops_and_search(client):
    stops = client.get("/api/stops").json()
    assert len(stops) >= 20
    found = client.get("/api/stops", params={"q": "ЦУМ"}).json()
    assert any(s["name"] == "ЦУМ" for s in found)


def test_vehicles_positions(client):
    v = client.get("/api/vehicles").json()
    assert len(v) > 50
    assert all(43.0 < b["lat"] < 43.5 and 76.6 < b["lon"] < 77.2 for b in v)


def test_arrivals_sorted(client):
    a = client.get("/api/stops/4/arrivals").json()
    assert a, "к ЦУМ всегда идут автобусы"
    etas = [x["eta_min"] for x in a]
    assert etas == sorted(etas)
    assert {"number", "eta_min", "status", "towards"} <= set(a[0])


def test_arrivals_unknown_stop(client):
    assert client.get("/api/stops/99999/arrivals").status_code == 404


def test_predict_eta_validation(client):
    r = client.post("/api/predict/eta", json={"route_id": 1, "hour": 25, "weekday": 1, "from_seq": 0,
                                              "n_stops": 2, "distance_km": 3})
    assert r.status_code == 422


# ---------- диспетчер (ФТ-3, ФТ-4, ФТ-6) ----------
def test_summary(client, dispatcher):
    s = client.get("/api/dispatcher/summary", headers=dispatcher).json()
    assert s["buses_on_line"] == s["on_time"] + s["delayed"]
    assert len(s["routes"]) == 8


def test_forecast(client, dispatcher):
    f = client.get("/api/routes/4/forecast", params={"start_hour": 16, "weekday": 1, "hours": 6},
                   headers=dispatcher).json()
    assert [p["hour"] for p in f["points"]] == list(range(16, 22))
    assert all(p["forecast"] >= 0 for p in f["points"])


def test_forecast_bad_params(client, dispatcher):
    assert client.get("/api/routes/4/forecast", params={"start_hour": 30}, headers=dispatcher).status_code == 422
    assert client.get("/api/routes/999/forecast", headers=dispatcher).status_code == 404


def test_recommendation_cycle(client, dispatcher, passenger):
    g = client.post("/api/recommendations/generate", params={"start_hour": 17, "weekday": 1},
                    headers=dispatcher).json()
    assert g["created"] > 0
    add = next(r for r in g["items"] if r["action"] == "add_bus")
    before = client.get("/api/dispatcher/summary", headers=dispatcher).json()["buses_on_line"]
    r = client.post(f"/api/recommendations/{add['id']}/accept", headers=dispatcher)
    assert r.status_code == 200 and r.json()["status"] == "accepted"
    after = client.get("/api/dispatcher/summary", headers=dispatcher).json()["buses_on_line"]
    assert after > before
    # повторное решение запрещено
    assert client.post(f"/api/recommendations/{add['id']}/reject", headers=dispatcher).status_code == 409
    # уведомления получили диспетчер и пассажир
    texts = [n["text"] for n in client.get("/api/notifications", headers=dispatcher).json()]
    assert any("принята" in t for t in texts)
    texts_p = [n["text"] for n in client.get("/api/notifications", headers=passenger).json()]
    assert any("увеличено количество автобусов" in t for t in texts_p)


def test_regeneration_replaces_pending(client, dispatcher):
    client.post("/api/recommendations/generate", params={"start_hour": 17, "weekday": 1}, headers=dispatcher)
    client.post("/api/recommendations/generate", params={"start_hour": 22, "weekday": 5}, headers=dispatcher)
    pending = client.get("/api/recommendations", headers=dispatcher).json()
    actions = {(r["route_id"], r["action"]) for r in pending}
    assert len(actions) == len(pending), "нет дублей"
    assert not any(r["action"] == "add_bus" for r in pending), "пиковые рекомендации устарели"


def test_reject(client, dispatcher):
    g = client.post("/api/recommendations/generate", params={"start_hour": 18, "weekday": 2},
                    headers=dispatcher).json()
    rid = g["items"][0]["id"]
    assert client.post(f"/api/recommendations/{rid}/reject", headers=dispatcher).json()["status"] == "rejected"


def test_metrics_endpoint(client, dispatcher):
    m = client.get("/api/model/metrics", headers=dispatcher).json()
    assert m["eta"]["selected"] and m["flow"]["selected"]


# ---------- администратор (ФТ-5) ----------
def test_bus_crud(client, admin):
    r = client.post("/api/admin/buses", json={"plate": "777 TT 02", "capacity": 90, "status": "reserve"}, headers=admin)
    assert r.status_code == 201
    bid = r.json()["id"]
    assert client.post("/api/admin/buses", json={"plate": "777 TT 02"}, headers=admin).status_code == 409
    r = client.put(f"/api/admin/buses/{bid}", json={"plate": "777 TT 02", "capacity": 90, "status": "on_line",
                                                     "route_id": 1}, headers=admin)
    assert r.json()["route_number"] == "2"
    assert client.delete(f"/api/admin/buses/{bid}", headers=admin).status_code == 204
    assert client.delete(f"/api/admin/buses/{bid}", headers=admin).status_code == 404


def test_bus_on_line_needs_route(client, admin):
    r = client.post("/api/admin/buses", json={"plate": "778 TT 02", "status": "on_line"}, headers=admin)
    assert r.status_code == 422


def test_stop_and_route_crud(client, admin):
    s = client.post("/api/admin/stops", json={"name": "Тестовая", "lat": 43.25, "lon": 76.9}, headers=admin).json()
    r = client.post("/api/admin/routes", json={"number": "T1", "name": "Тестовый", "stop_ids": [4, s["id"]]},
                    headers=admin)
    assert r.status_code == 201
    route_id = r.json()["id"]
    # «холодный старт»: прогноз для нового маршрута без истории работает
    disp = client.post("/api/auth/login", json={"username": "dispatcher", "password": "dispatcher"}).json()["token"]
    f = client.get(f"/api/routes/{route_id}/forecast", headers={"Authorization": "Bearer " + disp})
    assert f.status_code == 200
    assert client.delete(f"/api/admin/stops/{s['id']}", headers=admin).status_code == 409
    assert client.delete(f"/api/admin/routes/{route_id}", headers=admin).status_code == 204
    assert client.delete(f"/api/admin/stops/{s['id']}", headers=admin).status_code == 204


def test_stop_out_of_city(client, admin):
    r = client.post("/api/admin/stops", json={"name": "Москва", "lat": 55.7, "lon": 37.6}, headers=admin)
    assert r.status_code == 422


def test_schedule_crud(client, admin):
    r = client.post("/api/admin/schedules", json={"route_id": 1, "day_type": "weekend", "first_departure": "08:00",
                                                  "last_departure": "07:00", "interval_min": 10}, headers=admin)
    assert r.status_code == 422
    r = client.post("/api/admin/schedules", json={"route_id": 1, "day_type": "weekend", "first_departure": "07:00",
                                                  "last_departure": "22:00", "interval_min": 12}, headers=admin)
    assert r.status_code == 201
    sid = r.json()["id"]
    assert client.delete(f"/api/admin/schedules/{sid}", headers=admin).status_code == 204


def test_frontend_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "SmartTransit" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/vendor/leaflet/leaflet.js").status_code == 200
