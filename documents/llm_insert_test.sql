
drop table if exists root.chat_test;

create table if not exists root.chat_test(
   pk_id int generated always as identity primary key
  ,_timestamp timestamp not null default now()
 ,content json default null
);

drop function if exists root.insert_chat_test(p_content json);
create or replace function root.insert_chat_test(p_content json)
returns timestamp as $$
declare
    v_inserted_id timestamp;
begin
    insert into root.chat_test (content)
    values (p_content)
    returning _timestamp into v_inserted_id;

    return v_inserted_id;
end;
$$ language plpgsql;