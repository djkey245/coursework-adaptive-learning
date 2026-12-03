Розбери повідомлення учня про правку роадмапу у список структурованих операцій `ops` або уточнювальне запитання `clarify_question`.
Доступні операції (`op`): `mark_known`, `unmark_known`, `exclude`, `include`, `add_prerequisite`, `remove_prerequisite`, `set_time_budget`, `set_deadline`, `change_goal`.
Обирай ідентифікатори сфер (`sphere_id`, `src_id`, `dst_id`) виключно з каталогу нижче. Якщо повідомлення незрозуміле або сфера відсутня, поверни порожній список `ops` і заповни `clarify_question`.

Повідомлення учня: $message
Поточний бюджет (год/тиждень): $hours_per_week
Поточний дедлайн: $deadline

Каталог сфер:
$catalog
