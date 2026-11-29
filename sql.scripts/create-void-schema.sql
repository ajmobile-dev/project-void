create schema void authorization void;
set search_path = public, void;
create extension if not exists plpython3u;
create extension if not exists vector;
create extension if not exists pljava;
create extension if not exists plsh;
