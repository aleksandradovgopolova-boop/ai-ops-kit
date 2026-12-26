# -*- coding: utf-8 -*-
"""Общие хелперы и исходники-фикстуры для поведенческих тестов извлечения поверхностей.

Файл НЕ является тест-модулем (ведущий `_` в имени — pytest его не собирает; сторож мега-файлов
просит выносить общее в `_*_helpers.py`). Здесь живут только вспомогательные функции и строковые
исходники дочки, которые используют несколько парных тест-файлов
(`test_surface_extraction*.py`). Логика извлечения — в продуктовом модуле
`ai_ops_kit.checks.surface_extraction`, а не здесь.
"""
from __future__ import annotations


import re

from ai_ops_kit.validation.validate_feature_registry import DEFAULT_SCHEMA, load_schema
from ai_ops_kit.validation.validate_feature_registry import _check_object


def _assert_surface_schema(surfaces):
    schema = load_schema(DEFAULT_SCHEMA)
    sspec = schema["surface"]
    for i, surf in enumerate(surfaces):
        errors: list = []
        _check_object(sspec["fields"], sspec["required"], surf, f"surface[{i}]", errors)
        assert errors == [], f"запись не по схеме: {errors}"
        assert re.match(r"^[^:|]+:[0-9]+(\|.+)?$", surf["ref"]), surf["ref"]


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _cli_names(surfaces):
    return {s["ref"].split("|", 1)[1] for s in surfaces if s["kind"] == "cli"}


def _refs(surfaces, extractor):
    return {s["ref"] for s in surfaces if s["extractor"] == extractor}


def _screen_paths(surfaces, extractor):
    return {s["ref"].split("|", 1)[1]
            for s in surfaces if s["kind"] == "screen" and s["extractor"] == extractor}


def _route_paths(surfaces, extractor):
    return {s["ref"].split("|", 1)[1]
            for s in surfaces if s["kind"] == "route" and s["extractor"] == extractor}


def _api_ops(surfaces, extractor):
    return {s["ref"].split("|", 1)[1]
            for s in surfaces if s["kind"] == "api" and s["extractor"] == extractor}


# ─── Python web (route) ──────────────────────────────────────────────────────────────────────────

_FLASK = '''\
from flask import Flask
app = Flask(__name__)


@app.route("/users")
def list_users():
    return []


@app.post("/users")
def create_user():
    return {}
'''

_FASTAPI = '''\
from fastapi import APIRouter
router = APIRouter()


@router.get("/items/{item_id}")
async def read_item(item_id: int):
    return {"id": item_id}
'''

# Не доказано → verified-поверхностью быть НЕ должно.
_NOT_ROUTES = '''\
cache = {}


def build(app, prefix):
    # динамический маршрут: путь — переменная, не литерал
    app.add_url_rule(prefix + "/x", "x", lambda: None)


@cache.get  # атрибут .get, но это НЕ декоратор-Call с путём-литералом
def helper():
    return 1
'''


# ─── Python CLI (cli) ────────────────────────────────────────────────────────────────────────────

_ARGPARSE = '''\
import argparse

parser = argparse.ArgumentParser(prog="mytool")
sub = parser.add_subparsers()
sub.add_parser("build")
sub.add_parser("deploy")

name = "made-up"
sub.add_parser(name)  # имя — переменная, не литерал → verified быть НЕ должно
'''

_CLICK = '''\
import click


@click.group()
def cli():
    pass


@cli.command()
def do_thing():
    pass


@click.command("explicit-name")
def other():
    pass
'''

_PYPROJECT = '''\
[project]
name = "myproduct"

[project.scripts]
myproduct = "myproduct.cli:main"
mp-admin = "myproduct.admin:run"
'''

_SETUPCFG = '''\
[metadata]
name = myproduct

[options.entry_points]
console_scripts =
    mp-serve = myproduct.server:main
    mp-report = myproduct.report:main
'''


# ─── Python web E2 (Django / DRF / aiohttp) ──────────────────────────────────────────────────────

_DJANGO = '''\
from django.urls import path, re_path, include
from . import views

urlpatterns = [
    path("orders/", views.list_orders),
    re_path(r"^articles/(?P<year>[0-9]{4})/$", views.year_archive),
    path("blog/", include("blog.urls")),   # include(...) → НЕ конкретный маршрут
    path(dynamic_prefix, views.dynamic),   # путь-переменная → не доказано
]
'''

_DRF = '''\
from rest_framework import routers
from .views import UserViewSet

router = routers.DefaultRouter()
router.register(r"users", UserViewSet)
router.register(dyn_prefix, UserViewSet)   # префикс-переменная → не доказано
'''

_AIOHTTP = '''\
from aiohttp import web


async def handle(request):
    return web.Response()


async def create(request):
    return web.Response()


app = web.Application()
app.router.add_route("GET", "/status", handle)
app.router.add_get("/health", handle)
app.add_routes([
    web.get("/items", handle),
    web.post("/items", create),
])
app.router.add_get(built_path, handle)   # путь-переменная → не доказано
'''

# Чужой .register / .add_route БЕЗ импорта фреймворка — не должен дать verified.
_FOREIGN = '''\
class Registry:
    def register(self, prefix, target):
        ...


registry = Registry()
registry.register("plugins", object)


class Bus:
    def add_route(self, method, path, handler):
        ...


bus = Bus()
bus.add_route("SEND", "/topic", None)
'''


# ─── JS/TS фронтенд-экраны E3 (react / vue, вид screen) ──────────────────────────────────────────

_REACT_JSX = '''\
import { Routes, Route } from "react-router-dom";

export default function App() {
  return (
    <Routes>
      <Route path="/billing" element={<Billing />} />
      <Route path='/settings' element={<Settings />} />
      <Route path="/users/:id" element={<User />} />
      <Route index element={<Home />} />
    </Routes>
  );
}
'''

_REACT_OBJECT = '''\
import { createBrowserRouter } from "react-router-dom";

const router = createBrowserRouter([
  { path: "/dashboard", element: <Dashboard /> },
  { path: "/reports", element: <Reports /> },
]);
'''

_VUE_ROUTER = '''\
import { createRouter, createWebHistory } from "vue-router";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/billing", component: Billing },
    { path: "/account/:id", component: Account },
  ],
});
'''

# path из ПЕРЕМЕННОЙ / шаблон-строки / выражения — не литерал → screen быть НЕ должно.
_REACT_DYNAMIC = '''\
import { createBrowserRouter } from "react-router-dom";

const base = "/app";
const router = createBrowserRouter([
  { path: base },                 // переменная
  { path: `${base}/orders` },     // шаблон-строка
]);
'''

# Объект с ключом `path:` в файле БЕЗ индикатора роутера — не должен дать ложный экран.
_NOT_A_ROUTER = '''\
const config = {
  path: "/tmp/cache",   // это НЕ роутер: индикатора роутера в файле нет
  retries: 3,
};
'''


# ─── JS/TS серверные маршруты E4 (express / nest / next, вид route) ───────────────────────────────

_EXPRESS = '''\
const express = require("express");
const app = express();
const router = express.Router();

app.get("/health", (req, res) => res.send("ok"));
router.post("/users", (req, res) => res.json({}));
app.use("/admin", adminRouter);
app.get("/users/:id", (req, res) => res.json({}));

const key = req.get("X-Api-Key");          // .get у не-роутера, путь не с "/" → НЕ маршрут
app.get(dynamicPath, handler);             // путь-переменная → НЕ маршрут
app.get(`/tmpl/${x}`, handler);            // шаблон-строка → НЕ маршрут
'''

# Тот же .get/.post, но БЕЗ импорта express — не должен дать ложный маршрут.
_EXPRESS_FOREIGN = '''\
const cache = makeCache();
cache.get("/not-a-route");
emitter.post("/topic", payload);
'''

_NEST = '''\
import { Controller, Get, Post } from "@nestjs/common";

@Controller("cats")
export class CatsController {
  @Get()
  findAll() { return []; }

  @Get(":id")
  findOne() { return {}; }

  @Post("/adopt")
  adopt() { return {}; }
}
'''

# @Get/@Controller-похожие имена, но БЕЗ импорта @nestjs — не должны дать ложный маршрут.
_NEST_FOREIGN = '''\
@Controller("ghost")
class NotNest {
  @Get("/x")
  f() {}
}
'''


# ─── TS фронтенд-экраны E5 (angular, вид screen) ─────────────────────────────────────────────────

_ANGULAR_MODULE = '''\
import { NgModule } from "@angular/core";
import { RouterModule, Routes } from "@angular/router";

const routes: Routes = [
  { path: "billing", component: BillingComponent },
  { path: "users/:id", component: UserComponent },
  { path: "", redirectTo: "billing", pathMatch: "full" },
  { path: "**", component: NotFoundComponent },
];

@NgModule({
  imports: [RouterModule.forRoot(routes)],
})
export class AppRoutingModule {}
'''

# forChild + путь уже с ведущим "/" — нормализация не должна его удвоить.
_ANGULAR_FEATURE = '''\
import { RouterModule } from "@angular/router";

@NgModule({
  imports: [
    RouterModule.forChild([
      { path: "/reports", component: ReportsComponent },
    ]),
  ],
})
export class ReportsModule {}
'''

# path из ПЕРЕМЕННОЙ / шаблон-строки — не литерал → screen быть НЕ должно (файл — Angular).
_ANGULAR_DYNAMIC = '''\
import { Routes } from "@angular/router";
const base = "settings";
const routes: Routes = [
  { path: base },                 // переменная
  { path: `${base}/profile` },    // шаблон-строка
];
'''

# Объект с ключом `path:` в TS-файле БЕЗ индикатора Angular — не должен дать ложный экран.
_ANGULAR_NOT_A_ROUTER = '''\
export const config = {
  path: "dist/output",   // это НЕ Angular-роутер: индикатора в файле нет
  clean: true,
};
'''


# ─── Go серверные маршруты E6 (net/http / gin / chi / echo / gorilla, вид route) ──────────────────

# net/http: HandleFunc/Handle с литеральным путём. mux — *http.ServeMux, тот же .HandleFunc.
_GO_NET_HTTP = '''\
package main

import (
	"net/http"
)

func main() {
	http.HandleFunc("/health", healthHandler)
	mux := http.NewServeMux()
	mux.HandleFunc("/users", usersHandler)
	http.Handle("/static", fileServer)

	path := computePath()
	http.HandleFunc(path, dynamicHandler)                 // путь-переменная → НЕ маршрут
	http.HandleFunc("/v1"+version, versionedHandler)      // конкатенация → НЕ маршрут
}
'''

# gin: заглавные глаголы + Group("/prefix").
_GO_GIN = '''\
package main

import "github.com/gin-gonic/gin"

func main() {
	r := gin.Default()
	r.GET("/ping", pingHandler)
	r.POST("/users", createUser)
	r.PUT("/users/:id", updateUser)
	r.DELETE("/users/:id", deleteUser)
	r.PATCH("/users/:id", patchUser)
	admin := r.Group("/admin")
	admin.GET("/stats", statsHandler)

	r.GET(dynamicRoute, h)                                // переменная → НЕ маршрут
}
'''

# chi: CamelCase-глаголы + Route("/prefix", …) / Mount(...).
_GO_CHI = '''\
package main

import "github.com/go-chi/chi/v5"

func main() {
	r := chi.NewRouter()
	r.Get("/articles", listArticles)
	r.Post("/articles", createArticle)
	r.Route("/admin", func(r chi.Router) {
		r.Get("/dashboard", dashboard)
	})
	r.Mount("/api", apiRouter())
}
'''

# echo: те же заглавные глаголы, что и gin.
_GO_ECHO = '''\
package main

import "github.com/labstack/echo/v4"

func main() {
	e := echo.New()
	e.GET("/products", listProducts)
	e.POST("/orders", createOrder)
}
'''

# gorilla/mux: HandleFunc(...).Methods("GET") — метод из цепочки НЕ читаем, берём путь.
_GO_GORILLA = '''\
package main

import "github.com/gorilla/mux"

func main() {
	r := mux.NewRouter()
	r.HandleFunc("/products/{id}", productHandler).Methods("GET")
	r.HandleFunc("/checkout", checkoutHandler).Methods("POST")
}
'''

# Тот же .Get/.HandleFunc, но БЕЗ импорта Go-веба — не должен дать ложный маршрут.
_GO_FOREIGN = '''\
package main

import "example.com/internal/cache"

func main() {
	c := cache.New()
	c.Get("/not-a-route")
	registry.HandleFunc("/topic", nil)
}
'''


# ─── Java Spring серверные маршруты E7 (@*Mapping, вид route) ─────────────────────────────────────

# @RestController + class-@RequestMapping-префикс: префикс класса склеивается с путём метода.
# Покрыты: позиционный @GetMapping("/x"), @PostMapping без пути (→ префикс), @RequestMapping(value=)
# с method=, @GetMapping(produces=) без пути (→ префикс), @DeleteMapping(CONST) — путь-константа (пропуск).
_SPRING_REST_CONTROLLER = '''\
package com.example.api;

import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/users")
public class UserController {

    @GetMapping("/{id}")
    public User get(@PathVariable Long id) { return null; }

    @PostMapping
    public User create(@RequestBody User u) { return null; }

    @RequestMapping(value = "/search", method = RequestMethod.GET)
    public List<User> search() { return null; }

    @GetMapping(produces = "application/json")
    public List<User> all() { return null; }

    @DeleteMapping(USERS_PATH)
    public void remove() {}
}
'''

# @Controller без class-@RequestMapping: у методов свои пути, префикса нет.
_SPRING_PLAIN_CONTROLLER = '''\
package com.example.web;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PutMapping;

@Controller
public class HomeController {

    @GetMapping("/ping")
    public String ping() { return "ok"; }

    @PutMapping("/settings")
    public String settings() { return "settings"; }
}
'''

# Путь-НЕ-литерал: позиционная константа, value=константа, массив путей, шаблон-конкатенация.
# Файл — валидный Spring (индикатор есть), но ни один такой путь маршрутом стать не должен.
_SPRING_DYNAMIC = '''\
package com.example.api;

import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping(BASE_PATH)
public class DynController {

    @GetMapping(ORDERS_PATH)
    public Object one() { return null; }

    @PostMapping(value = ORDERS)
    public Object two() { return null; }

    @GetMapping({"/a", "/b"})
    public Object arr() { return null; }
}
'''

# Те же аннотации, но БЕЗ индикатора Spring (нет импорта аннотаций и нет @RestController/@Controller) —
# не должны дать ложный маршрут.
_SPRING_FOREIGN = '''\
package com.other;

public class NotSpring {

    @GetMapping("/ghost")
    public Object phantom() { return null; }
}
'''


# ─── GraphQL SDL операции E8 (вид `api`) ─────────────────────────────────────────────────────────

# Полная схема: корневые Query/Mutation/Subscription + extend Query — их поля суть операции API.
# Обычный `type Order`, `input`, `enum` — модель данных, НЕ операции. Комментарии `#` и описания
# (`"""…"""`, `"…"`, дефолт-строка аргумента) НЕ должны давать ложных полей.
_GRAPHQL_SCHEMA = '''\
# Product API schema
"""Root query operations."""
type Query {
  # list all orders
  orders: [Order!]!
  order(id: ID!): Order
  "single-line description"
  search(q: String = "default"): [Order]
}

type Mutation {
  createOrder(input: CreateOrderInput!): Order
  deleteOrder(id: ID!): Boolean
}

type Subscription {
  orderUpdated(id: ID!): Order
}

extend type Query {
  health: String
}

type Order {
  id: ID!
  total: Float
  # this field is NOT an operation
  status: String
}

input CreateOrderInput {
  sku: String!
  qty: Int
}

enum OrderStatus {
  PENDING
  SHIPPED
}
'''

# Комментарий и docstring внутри корневого блока не должны породить ложное поле.
_GRAPHQL_COMMENTS = '''\
type Query {
  """
  fakeField: String   # это ВНУТРИ docstring — не операция
  """
  # commentedOut: Boolean — это комментарий, не операция
  realField: String
}
'''

# Только модели данных, ни одного корневого типа → операций нет.
_GRAPHQL_MODELS_ONLY = '''\
type Order {
  id: ID!
  items: [Item]
}

type Item {
  name: String
}
'''

# Клиентский operation-документ (query/mutation ...), а НЕ схема: нет `type Query` → операций нет.
_GRAPHQL_CLIENT_DOC = '''\
# client operation document, not a schema
query GetOrders {
  orders {
    id
  }
}

mutation CreateOne($input: CreateOrderInput!) {
  createOrder(input: $input) {
    id
  }
}
'''


# ─── Ruby on Rails серверные маршруты E9 (config/routes.rb, вид `route`) ──────────────────────────

# Полный routes.rb: глаголы get/post/…, root, resources (мн.ч.), resource (ед.ч.), namespace/scope
# префиксы. Плюс ловушки: путь-символ, интерполяция, путь-переменная, комментарий с фейковым get.
_RAILS_ROUTES = '''\
Rails.application.routes.draw do
  root "home#index"

  get "/health", to: "system#health"
  post "/login", to: "sessions#create"
  delete "/logout", to: "sessions#destroy"

  resources :orders
  resource :profile

  namespace :admin do
    get "/stats", to: "admin#stats"
    resources :reports
  end

  scope "/api" do
    get "/ping", to: "api#ping"
  end

  # get "/commented-out"  -> это комментарий, не маршрут
  get :dashboard              # символ, не строковый литерал -> пропуск
  get "/dyn/" + suffix        # склейка -> пропуск
  get some_path               # переменная -> пропуск
end
'''

# Интерполяция в двойных кавычках (`"/users/#{id}"`) — динамика, маршрутом стать НЕ должна. Держим в
# отдельной фикстуре, чтобы не воевать с экранированием тройных кавычек Python.
_RAILS_INTERPOLATION = '''\
Rails.application.routes.draw do
  get "/users/#{id}"
  get "/plain"
end
'''

# Вложенный resources внутри resources-блока (member/collection тоже) — глубже 1 не разбираем.
_RAILS_NESTED = '''\
Rails.application.routes.draw do
  resources :orders do
    member do
      get "/preview"
    end
    resources :line_items
  end
end
'''

# .rb БЕЗ индикатора Rails (нет routes.draw, имя не routes.rb) — чужой resources/get не даёт маршрутов.
_RAILS_FOREIGN = '''\
class Cache
  def get(key)
    @store[key]
  end
end

resources = %i[a b c]
'''


# ─── ASP.NET Core серверные маршруты E10 (attribute routing + Minimal APIs, вид `route`) ──────────

# [ApiController] + class-[Route("api/[controller]")]: префикс склеивается с путём метода, токен
# [controller] разрешается именем класса без суффикса Controller (UsersController → Users). Покрыты:
# [HttpGet] без пути (→ префикс), [HttpGet("{id}")] позиционный, [HttpPost], [HttpPut]/[HttpDelete] с
# путём, [HttpGet("search", Name=…)] (позиц. литерал + именованное свойство), [HttpDelete(CONST)] —
# путь-константа (пропуск).
_ASPNET_CONTROLLER = '''\
using Microsoft.AspNetCore.Mvc;

namespace Shop.Api;

[ApiController]
[Route("api/[controller]")]
public class UsersController : ControllerBase
{
    [HttpGet]
    public IActionResult List() => Ok();

    [HttpGet("{id}")]
    public IActionResult GetOne(int id) => Ok();

    [HttpPost]
    public IActionResult Create() => Ok();

    [HttpPut("{id}")]
    public IActionResult Update(int id) => Ok();

    [HttpDelete("{id}")]
    public IActionResult Remove(int id) => Ok();

    [HttpGet("search", Name = "SearchUsers")]
    public IActionResult Search() => Ok();

    [HttpDelete(RoutesConst.Purge)]
    public IActionResult Purge() => Ok();
}
'''

# [ApiController] без class-[Route]: у методов абсолютные пути. Плюс method-уровневый [Route("/x")]
# (без HTTP-глагола) как самостоятельный источник пути.
_ASPNET_PLAIN_CONTROLLER = '''\
using Microsoft.AspNetCore.Mvc;

[ApiController]
public class HealthController : ControllerBase
{
    [HttpGet("/health")]
    public IActionResult Check() => Ok();

    [Route("/status")]
    public IActionResult Status() => Ok();
}
'''

# Minimal APIs: app.MapGet/MapPost/MapPut/MapDelete с литеральным путём. Индикатор файла — сам вызов
# Map*(. Плюс ловушки: путь-переменная и C#-интерполяция $"…" — не маршруты.
_ASPNET_MINIMAL = '''\
var builder = WebApplication.CreateBuilder(args);
var app = builder.Build();

app.MapGet("/ping", () => "pong");
app.MapPost("/orders", (Order o) => Results.Ok());
app.MapPut("/orders/{id}", (int id) => Results.Ok());
app.MapDelete("/orders/{id}", (int id) => Results.Ok());

var routePath = "/dynamic";
app.MapGet(routePath, () => "no");          // переменная → НЕ маршрут
app.MapGet($"/tmpl/{x}", () => "no");       // интерполяция → НЕ маршрут

app.Run();
'''

# Путь-НЕ-литерал во всех формах (class-[Route] константа, [HttpGet(CONST)], интерполяция $"…").
# Файл — валидный ASP.NET (индикатор [ApiController]), но ни один такой путь маршрутом стать не должен.
_ASPNET_DYNAMIC = '''\
using Microsoft.AspNetCore.Mvc;

[ApiController]
[Route(BasePath)]
public class DynController : ControllerBase
{
    [HttpGet(OrdersRoute)]
    public IActionResult One() => Ok();

    [HttpPost($"/orders/{Version}")]
    public IActionResult Two() => Ok();
}
'''

# Тот же [Route("…")], но БЕЗ индикатора ASP.NET (нет Microsoft.AspNetCore / [ApiController] / [Http*]
# / Map*() — сам по себе [Route] индикатором НЕ считается) — не должен дать ложный маршрут.
_ASPNET_FOREIGN = '''\
namespace Other;

public class NotAspNet
{
    [Route("/ghost")]
    public object Phantom() => null;
}
'''


# ─── gRPC Protocol Buffers операции E11 (вид `api`, ТЕКСТОВЫЙ разбор .proto) ──────────────────────

# Полная схема: service с unary и streaming rpc; их имена суть операции API (<Svc>/<Rpc>). Обычные
# message/enum — модель данных, НЕ операции. Комментарии `//` и `/* */` НЕ должны давать ложных rpc.
_GRPC_SERVICE = '''\
syntax = "proto3";
package shop.v1;

// Order management service.
service OrderService {
  // create a new order
  rpc CreateOrder(CreateOrderRequest) returns (Order);
  rpc GetOrder(GetOrderRequest) returns (Order);
  rpc ListOrders(ListOrdersRequest) returns (stream Order);   // server streaming
  rpc Chat(stream ChatMsg) returns (stream ChatMsg);          // bidi streaming
}

message CreateOrderRequest {
  string sku = 1;
  int32 qty = 2;
  // rpc NotAnOperation(Foo) returns (Bar);  — это ВНУТРИ message-комментария, не операция
}

message Order {
  string id = 1;
  double total = 2;
}

enum OrderStatus {
  PENDING = 0;
  SHIPPED = 1;
}
'''

# Два сервиса в одном файле — префикс сервиса разводит одноимённые rpc (Ping в обоих).
_GRPC_MULTI_SERVICE = '''\
syntax = "proto3";

service HealthService {
  rpc Ping(PingRequest) returns (PongResponse);
}

service AdminService {
  rpc Ping(PingRequest) returns (PongResponse);
  rpc Shutdown(ShutdownRequest) returns (ShutdownResponse);
}
'''

# Только модели данных, ни одного service → операций нет.
_GRPC_MODELS_ONLY = '''\
syntax = "proto3";

message User {
  string id = 1;
  string name = 2;
}

enum Role {
  GUEST = 0;
  ADMIN = 1;
}
'''

# Комментарии `//`, блочный `/* */` и строковый литерал опции с текстом "rpc …" не должны дать rpc.
_GRPC_COMMENTS = '''\
syntax = "proto3";

/*
 rpc FakeBlock(Foo) returns (Bar);   // это ВНУТРИ блочного комментария — не операция
*/
service EchoService {
  // rpc CommentedOut(Foo) returns (Bar);   — строчный комментарий, не операция
  option (some.custom) = "rpc StringLiteral(Foo) returns (Bar);";
  rpc Echo(EchoRequest) returns (EchoResponse);
}
'''

# ─── tRPC-роутер операции E16 (вид `api`, ТЕКСТОВЫЙ разбор .ts) ───────────────────────────────────

# Полный роутер: query/mutation/subscription-процедуры + обычное поле (meta, НЕ процедура) + вложенный
# роутер (orders → namespace orders.*). Комментарии `//`/`/* */` и строки НЕ должны давать ложных
# процедур (строка содержит текст ".query(" — маскируется).
_TRPC_ROUTER = '''\
import { initTRPC } from "@trpc/server";
import { z } from "zod";

const t = initTRPC.create();
export const publicProcedure = t.procedure;

export const appRouter = t.router({
  // list all orders
  getOrders: publicProcedure.query(() => {
    return [];
  }),
  createOrder: publicProcedure
    .input(z.object({ sku: z.string() }))
    .mutation(({ input }) => {
      return { id: 1, note: "call .query( in a string is not a procedure" };
    }),
  onOrderUpdate: publicProcedure.subscription(() => {
    return observable(() => {});
  }),
  meta: { description: "not a procedure", router: true },
  orders: t.router({
    list: publicProcedure.query(() => []),
    remove: publicProcedure.mutation(() => ({})),
  }),
});
'''

# createTRPCRouter + строковый литеральный ключ ("with-dash") + вычисляемый ключ (пропуск).
_TRPC_CREATE_ROUTER = '''\
import { createTRPCRouter, publicProcedure } from "~/server/api/trpc";

const DYN = "runtime";

export const catRouter = createTRPCRouter({
  getAll: publicProcedure.query(() => []),
  "with-dash": publicProcedure.mutation(() => ({})),
  [DYN]: publicProcedure.query(() => null),
});
'''

# Битый .ts: незакрытый объект роутера (нет `}`) — не валит скан и не даёт фантомной операции.
_TRPC_BROKEN = '''\
import { createTRPCRouter, publicProcedure } from "@trpc/server";

export const ghostRouter = createTRPCRouter({
  vanish: publicProcedure.query(() => []),
'''

# .ts БЕЗ индикатора tRPC, но с полем `router` и вызовом `.query()` — чужой файл, не должен дать операций.
_TRPC_FOREIGN = '''\
import { useRouter } from "next/router";

export function useData() {
  const router = useRouter();
  const rows = db.select().query();
  const config = { path: "/home", query: "SELECT 1" };
  return { router, rows, config };
}
'''


# ─── OpenAPI/Swagger спеки E12 (вид `route`, СТРУКТУРНЫЙ разбор .yaml/.yml/.json) ─────────────────

def _openapi_ops(surfaces, extractor):
    """Символы маршрутов OpenAPI ('<METHOD> <path>') конкретного экстрактора."""
    return {s["ref"].split("|", 1)[1]
            for s in surfaces if s["kind"] == "route" and s["extractor"] == extractor}


# OpenAPI 3.x YAML: индикатор `openapi: 3.0.3`, секция paths с несколькими путями и методами.
# components/schemas — модели данных, НЕ эндпоинты (их поля/типы маршрутами стать не должны).
_OPENAPI_3_YAML = '''\
openapi: 3.0.3
info:
  title: Orders API
  version: "1.0"
paths:
  /orders:
    get:
      summary: list orders
      responses:
        "200":
          description: ok
    post:
      summary: create order
      responses:
        "201":
          description: created
  /orders/{id}:
    get:
      summary: get one order
      responses:
        "200":
          description: ok
    delete:
      summary: remove order
      responses:
        "204":
          description: gone
components:
  schemas:
    Order:
      type: object
      properties:
        id:
          type: string
        get:
          type: string
'''

# Swagger/OpenAPI 2.0 YAML: индикатор `swagger: "2.0"`. Тот же paths, метод put.
_SWAGGER_2_YAML = '''\
swagger: "2.0"
info:
  title: Legacy API
  version: "1.0"
basePath: /v1
paths:
  /users:
    get:
      responses:
        "200":
          description: ok
  /users/{id}:
    put:
      responses:
        "200":
          description: ok
'''

# OpenAPI 3.x JSON: тот же контракт, но в JSON — грузится json.loads, не yaml.
_OPENAPI_3_JSON = '''\
{
  "openapi": "3.0.0",
  "info": { "title": "Catalog API", "version": "1.0" },
  "paths": {
    "/products": {
      "get": { "summary": "list", "responses": { "200": { "description": "ok" } } },
      "post": { "summary": "add", "responses": { "201": { "description": "created" } } }
    },
    "/products/{sku}": {
      "patch": { "summary": "update", "responses": { "200": { "description": "ok" } } }
    }
  },
  "components": {
    "schemas": {
      "Product": { "type": "object", "properties": { "sku": { "type": "string" } } }
    }
  }
}
'''

# НЕ-OpenAPI JSON (обычный package.json) — БЕЗ top-level ключа openapi/swagger. Слово "swagger"
# встречается лишь как имя зависимости (в значении, не в ключе верхнего уровня) → не спека, пусто.
_PACKAGE_JSON = '''\
{
  "name": "my-app",
  "version": "1.0.0",
  "scripts": { "start": "node index.js" },
  "dependencies": { "swagger-ui-express": "^4.6.0", "express": "^4.18.0" },
  "paths": { "src": "./src" }
}
'''

# НЕ-OpenAPI YAML (обычный CI-конфиг) — ни openapi, ни swagger, есть ключ paths с чужим смыслом.
_PLAIN_YAML = '''\
name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    paths:
      - src/**
    steps:
      - run: make test
'''

# Спека только с components/definitions, БЕЗ paths → эндпоинтов нет (модели данных не маршруты).
_OPENAPI_MODELS_ONLY = '''\
openapi: 3.0.1
info:
  title: Types Only
  version: "1.0"
components:
  schemas:
    Order:
      type: object
      properties:
        id:
          type: string
'''

# Битый YAML с индикатором openapi — разбор падает, но скан не валится (возвращает пусто).
_OPENAPI_BROKEN_YAML = '''\
openapi: 3.0.0
paths:
  /orders:
    get:
      responses: [unbalanced
'''


# ─── Phoenix серверные маршруты E13 (router.ex, Elixir, вид `route`) ──────────────────────────────

# Полный router.ex: `use MyAppWeb, :router`-индикатор, глаголы get/post/…, resources, scope-префиксы
# (позиционный и с alias). Плюс ловушки: путь-переменная, атом-параметр, интерполяция, комментарии.
_PHOENIX_ROUTER = '''\
defmodule MyAppWeb.Router do
  use MyAppWeb, :router

  pipeline :browser do
    plug :accepts, ["html"]
    plug :fetch_session
  end

  scope "/", MyAppWeb do
    pipe_through :browser

    get "/", PageController, :index
    get "/health", SystemController, :health
    post "/login", SessionController, :create
    delete "/logout", SessionController, :delete
    resources "/orders", OrderController
  end

  scope "/admin", MyAppWeb.Admin do
    get "/stats", DashboardController, :stats
    resources "/reports", ReportController
  end

  scope path: "/api", alias: MyAppWeb.Api do
    get "/ping", HealthController, :ping
  end

  # get "/commented", PageController, :ghost   -> это комментарий, не маршрут
  get some_path, PageController, :dynamic       # переменная -> пропуск
  get :dashboard, PageController, :dashboard    # атом-параметр вместо строки -> пропуск
end
'''

# Интерполяция в двойных кавычках (`"/users/#{id}"`) — динамика, маршрутом стать НЕ должна. Держим в
# отдельной фикстуре, чтобы не воевать с экранированием тройных кавычек Python.
_PHOENIX_INTERPOLATION = '''\
defmodule MyAppWeb.Router do
  use Phoenix.Router

  get "/users/#{id}", UserController, :show
  get "/plain", PageController, :plain
end
'''

# Вложенный resources внутри resources-блока (member/collection тоже) — глубже 1 не разбираем.
_PHOENIX_NESTED = '''\
defmodule MyAppWeb.Router do
  use Phoenix.Router

  resources "/orders", OrderController do
    get "/preview", OrderController, :preview
    resources "/line_items", LineItemController
  end
end
'''

# .ex БЕЗ индикатора Phoenix (нет Phoenix.Router, нет `, :router`, имя не router.ex) — чужой
# get/resources не даёт маршрутов.
_PHOENIX_FOREIGN = '''\
defmodule MyApp.Cache do
  def get(key) do
    Map.get(@store, key)
  end

  def resources("/orders") do
    :ok
  end
end
'''


# ─── Laravel серверные маршруты E14 (routes/*.php, вид `route`, ТЕКСТОВЫЙ разбор .php) ────────────

# Полный routes/web.php: глаголы Route::get/post/…, resource (7 RESTful), prefix-группы (fluent и
# array). Плюс ловушки: путь-переменная, интерполяция двойных кавычек, склейка через `.`, комментарии
# `//`/`#`/блочный с фейковым Route::get.
_LARAVEL_WEB = '''\
<?php

use Illuminate\\Support\\Facades\\Route;

Route::get('/health', [HealthController::class, 'show']);
Route::post('/login', 'AuthController@login');
Route::delete('/logout', [AuthController::class, 'logout']);

Route::resource('orders', OrderController::class);

Route::prefix('admin')->group(function () {
    Route::get('/stats', [AdminController::class, 'stats']);
    Route::resource('reports', ReportController::class);
});

Route::group(['prefix' => 'api'], function () {
    Route::get('/ping', [ApiController::class, 'ping']);
});

// Route::get('/commented-out', ...);  -> это строчный комментарий, не маршрут
# Route::get('/hash-comment', ...);    -> тоже комментарий
/* Route::get('/block-comment', ...); */
Route::get($somePath, 'C@m');            // переменная -> пропуск
Route::get("/users/{$id}", 'C@m');       // интерполяция двойных кавычек -> пропуск
Route::get('/dyn/' . $suffix, 'C@m');    // склейка через . -> пропуск
'''

# API-ресурс: без форм create/edit (5 маршрутов). Отдельная фикстура для чистой проверки набора.
_LARAVEL_API_RESOURCE = '''\
<?php

use Illuminate\\Support\\Facades\\Route;

Route::apiResource('orders', OrderController::class);
'''

# .php БЕЗ индикатора Laravel (не в routes/, нет фасада Route:: и use-импорта) — чужой ->get не даёт
# маршрутов.
_LARAVEL_FOREIGN = '''\
<?php

class Router
{
    public function get($path)
    {
        return $this->routes[$path];
    }
}

$router = new Router();
$router->get('/not-a-route');
'''


# ─── Ktor серверные маршруты E15 (Kotlin DSL `routing { … }`, вид `route`, ТЕКСТОВЫЙ разбор .kt) ──

# Полный routing-блок: method-вызовы get/post с литеральным путём, блок route("/users") с вложенным
# bare get (= сам префикс) и get("/{id}"), ВЛОЖЕННЫЙ route (склейка префиксов), обёртка authenticate
# (её семантику не осмысляем — вложенный метод виден как обычный маршрут). Ловушки: путь-переменная,
# интерполяция `$…`, закомментированный get.
_KTOR_ROUTING = '''\
package com.example

import io.ktor.server.application.*
import io.ktor.server.routing.*

fun Application.module() {
    routing {
        get("/health") { call.respondText("ok") }
        post("/login") { call.respond(HttpStatusCode.OK) }

        route("/users") {
            get { call.respond(users) }
            get("/{id}") { call.respond(user) }
            post("/{id}/activate") { call.respond() }

            route("/{id}/posts") {
                get { call.respond(posts) }
            }
        }

        authenticate("auth-jwt") {
            get("/me") { call.respond(me) }
        }

        get(dynamicPath) { call.respond() }          // путь-переменная -> пропуск
        get("/search/$query") { call.respond() }     // интерполяция -> пропуск
        // get("/commented-out") { }                 -> комментарий, не маршрут
    }
}
'''

# Extension-функция `fun Route.…()` БЕЗ обёртки routing { } — экстрактор сканирует весь файл (индикатор
# io.ktor), а не только тело routing. Проверяет вложенные методы блока route и глагол delete.
_KTOR_ROUTE_EXTENSION = '''\
package com.example.routes

import io.ktor.server.routing.*

fun Route.orderRoutes() {
    route("/orders") {
        get { call.respond(orders) }
        post { call.respond() }
        delete("/{id}") { call.respond() }
    }
}
'''

# Индикатор — `install(Routing)` (не routing {}); сырой тройной строковый литерал как путь.
_KTOR_INSTALL_INDICATOR = '''\
package com.example

fun Application.module() {
    install(Routing) {
        get("""/raw/path""") { call.respond() }
    }
}
'''

# Путь-НЕ-литерал во всех формах: блок route с ПЕРЕМЕННЫМ префиксом (вложенные пути неразрешимы →
# пропуск), путь-переменная, интерполяция. Файл — валидный Ktor (импорт есть), но литеральным путём
# обладает только patch("/plain").
_KTOR_DYNAMIC = '''\
package com.example

import io.ktor.server.routing.*

fun Application.module() {
    routing {
        route(basePrefix) {
            get("/inside") { call.respond() }
        }
        get(pathVar) { call.respond() }
        put("/v/$version") { call.respond() }
        patch("/plain") { call.respond() }
    }
}
'''

# .kt БЕЗ индикатора Ktor (нет io.ktor / routing / install(Routing)) — чужой `.get(...)` (член объекта)
# не должен дать ложный маршрут.
_KTOR_FOREIGN = '''\
package com.example.util

class Cache {
    fun get(key: String) = store[key]
}

fun demo() {
    val cache = Cache()
    cache.get("/not-a-route")
    val handlers = mutableMapOf<String, Any>()
    handlers.get("/topic")
}
'''


# ─── AsyncAPI спеки E17 (вид `api`, СТРУКТУРНЫЙ разбор .yaml/.yml/.json) ───────────────────────────

# AsyncAPI 2.x YAML: индикатор `asyncapi: 2.6.0`, операции — пары канал+publish/subscribe в channels.
# components/messages — модели данных/сообщения, НЕ операции.
_ASYNCAPI_2_YAML = '''\
asyncapi: "2.6.0"
info:
  title: Orders Events
  version: "1.0"
channels:
  order/created:
    publish:
      summary: inform about a new order
      operationId: onOrderCreated
    subscribe:
      summary: emit when order is created
  order/cancelled:
    subscribe:
      summary: emit when order is cancelled
components:
  messages:
    OrderCreated:
      payload:
        type: object
        properties:
          id:
            type: string
'''

# AsyncAPI 3.x YAML: индикатор `asyncapi: 3.0.0`, операции вынесены в top-level `operations`.
# channels в 3.x НЕ несут publish/subscribe (адрес + messages) → 2.x-ветка на них молчит.
_ASYNCAPI_3_YAML = '''\
asyncapi: "3.0.0"
info:
  title: Orders Events
  version: "1.0"
operations:
  sendOrder:
    action: send
    channel:
      $ref: '#/channels/orders'
  receiveOrder:
    action: receive
    channel:
      $ref: '#/channels/orders'
channels:
  orders:
    address: order.events
    messages:
      OrderMessage:
        $ref: '#/components/messages/OrderCreated'
'''

# AsyncAPI 3.x JSON: тот же контракт top-level operations, но в JSON — грузится json.loads.
_ASYNCAPI_3_JSON = '''\
{
  "asyncapi": "3.0.0",
  "info": { "title": "Billing Events", "version": "1.0" },
  "operations": {
    "publishInvoice": { "action": "send", "channel": { "$ref": "#/channels/invoices" } },
    "consumeInvoice": { "action": "receive", "channel": { "$ref": "#/channels/invoices" } }
  },
  "channels": {
    "invoices": { "address": "invoice.events" }
  }
}
'''

# Битый YAML с индикатором asyncapi — разбор падает, но скан не валится (возвращает пусто).
_ASYNCAPI_BROKEN_YAML = '''\
asyncapi: "2.0.0"
channels:
  order/created:
    publish: [unbalanced
'''
