
python app.py

# app.py
import re
import io
from flask import Flask, request, render_template, jsonify
import pandas as pd
from ortools.sat.python import cp_model

app = Flask(__name__, template_folder="templates", static_folder="static")

DAYS_NAME = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DAYS_MAP = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}

def parse_availability(avail_str, days, periods):
    """
    Accept tokens like: Mon1;Tue3;Wed (means all periods that day) or numeric 0:1 or "1"
    Returns set of (day_index, period_index)
    """
    if avail_str is None:
        return set((d, p) for d in range(days) for p in range(periods))
    s = str(avail_str).strip()
    if s == "" or s.lower() in ("nan", "none"):
        return set((d, p) for d in range(days) for p in range(periods))
    tokens = re.split(r'[;,\|]+', s)
    slots = set()
    for tok in tokens:
        tok = tok.strip()
        if not tok:
            continue
        # collect digits and letters
        digits = re.findall(r'\d+', tok)
        letters = re.findall(r'[A-Za-z]+', tok)
        if letters:
            day_key = letters[0].lower()
            if day_key in DAYS_MAP:
                d = DAYS_MAP[day_key]
                if digits:
                    p = int(digits[0]) - 1
                    if 0 <= d < days and 0 <= p < periods:
                        slots.add((d, p))
                else:
                    # whole day
                    for p in range(periods):
                        slots.add((d, p))
                continue
        # fallback: numbers only like "1" -> period 1 on all days
        if digits:
            if len(digits) == 1:
                p = int(digits[0]) - 1
                if 0 <= p < periods:
                    for d in range(days):
                        slots.add((d, p))
            elif len(digits) >= 2:
                d = int(digits[0])
                p = int(digits[1]) - 1
                if 0 <= d < days and 0 <= p < periods:
                    slots.add((d, p))
    # ensure we only return slots within requested week
    return set((d, p) for (d, p) in slots if 0 <= d < days and 0 <= p < periods)

def load_csv_data(teachers_file, classes_file, subjects_file, days, periods):
    teachers_df = pd.read_csv(teachers_file)
    classes_df = pd.read_csv(classes_file)
    subjects_df = pd.read_csv(subjects_file)

    # load teachers
    teachers = {}
    idx_counter = 0
    for _, r in teachers_df.iterrows():
        tid = str(r["id"]).strip()
        name = str(r.get("name", "")).strip()
        subj_raw = r.get("subjects", "")
        subj_set = set()
        if pd.notna(subj_raw) and str(subj_raw).strip() != "":
            for s in re.split(r'[;,]+', str(subj_raw)):
                s2 = s.strip()
                if s2:
                    subj_set.add(s2)
        avail_raw = r.get("availability", "")
        avail_slots = parse_availability(avail_raw, days, periods)
        teachers[tid] = {
            "id": tid,
            "name": name or tid,
            "subjects": subj_set,
            "availability": avail_slots,
            "idx": idx_counter,
        }
        idx_counter += 1

    # load classes
    classes = []
    class_id_to_index = {}
    for i, r in classes_df.iterrows():
        cid = str(r["id"]).strip()
        cname = str(r.get("name", cid)).strip()
        class_id_to_index[cid] = len(classes)
        classes.append({"id": cid, "name": cname, "subjects": []})

    # load subjects (per class)
    for _, r in subjects_df.iterrows():
        cid = str(r["class_id"]).strip()
        if cid not in class_id_to_index:
            # skip or warn
            continue
        subj_code = str(r["subject_code"]).strip()
        subj_name = str(r.get("subject_name", subj_code)).strip()
        periods_needed = int(r.get("periods_per_week", 0))
        possible_raw = r.get("possible_teachers", "")
        possible_list = []
        if pd.notna(possible_raw) and str(possible_raw).strip() != "":
            for t in re.split(r'[;,]+', str(possible_raw)):
                t2 = t.strip()
                if t2:
                    possible_list.append(t2)
        classes[class_id_to_index[cid]]["subjects"].append({
            "code": subj_code,
            "name": subj_name,
            "periods": periods_needed,
            "possible_teachers": possible_list
        })

    return teachers, classes

def build_and_solve(teachers, classes, days, periods, solver_time_limit_seconds=30):
    """
    Build CP-SAT model and solve. Returns schedule dict or error message.
    """
    # basic feasibility check: sum of required periods per class <= days*periods
    for c in classes:
        total_req = sum(s["periods"] for s in c["subjects"])
        if total_req > days * periods:
            return {"error": f"class {c['name']} requires {total_req} periods/week but only {days*periods} are available."}

    # map teacher idx -> teacher record
    teachers_by_idx = {v["idx"]: v for v in teachers.values()}

    model = cp_model.CpModel()
    y_vars = {}   # key: (c_idx,d,p,s_idx,t_idx) -> BoolVar
    z_vars = {}   # key: (c_idx,d,p,s_idx) -> BoolVar (subject s is assigned at that slot)
    free_vars = {}  # key: (c_idx,d,p) -> BoolVar (slot left free)
    # build allowed teacher lists per class/subject
    class_allowed = []  # list per class of lists per subject of allowed teacher idxs
    for c_idx, c in enumerate(classes):
        subj_allowed = []
        for s in c["subjects"]:
            allowed = set()
            # first consider explicit possible_teachers
            for tid in s["possible_teachers"]:
                if tid in teachers:
                    allowed.add(teachers[tid]["idx"])
            # also consider any teacher who listed the subject in their subjects list
            for tid, tinfo in teachers.items():
                if s["code"] in tinfo["subjects"]:
                    allowed.add(tinfo["idx"])
            # if still empty, allow any teacher (will be filtered by availability later)
            if not allowed:
                for tid, tinfo in teachers.items():
                    allowed.add(tinfo["idx"])
            subj_allowed.append(sorted(list(allowed)))
        class_allowed.append(subj_allowed)

    # create y variables only when teacher is available at specific (d,p)
    for c_idx, c in enumerate(classes):
        for s_idx, subj in enumerate(c["subjects"]):
            allowed_teachers = class_allowed[c_idx][s_idx]
            for d in range(days):
                for p in range(periods):
                    for t_idx in allowed_teachers:
                        tinfo = teachers_by_idx[t_idx]
                        if (d, p) not in tinfo["availability"]:
                            continue  # teacher not available that slot
                        key = (c_idx, d, p, s_idx, t_idx)
                        y_vars[key] = model.NewBoolVar(f"y_c{c_idx}_d{d}_p{p}_s{s_idx}_t{t_idx}")

    # free var fallback (if no valid assignment exists for a slot we allow it to be free)
    for c_idx, c in enumerate(classes):
        for d in range(days):
            for p in range(periods):
                free_vars[(c_idx, d, p)] = model.NewBoolVar(f"free_c{c_idx}_d{d}_p{p}")

    # z vars and link z = sum_t y
    for c_idx, c in enumerate(classes):
        for s_idx, subj in enumerate(c["subjects"]):
            for d in range(days):
                for p in range(periods):
                    # collect y variables that correspond to this (c,d,p,s_idx)
                    y_list = []
                    for t_idx in class_allowed[c_idx][s_idx]:
                        key = (c_idx, d, p, s_idx, t_idx)
                        if key in y_vars:
                            y_list.append(y_vars[key])
                    if y_list:
                        z = model.NewBoolVar(f"z_c{c_idx}_d{d}_p{p}_s{s_idx}")
                        z_vars[(c_idx, d, p, s_idx)] = z
                        model.Add(sum(y_list) == z)
                    else:
                        # no teacher can teach this subject at that slot (due to avail). no z var created.
                        pass

    # constraint: for each class, day, period -> exactly one assignment OR free
    for c_idx, c in enumerate(classes):
        for d in range(days):
            for p in range(periods):
                y_list = []
                for s_idx, subj in enumerate(c["subjects"]):
                    for t_idx in class_allowed[c_idx][s_idx]:
                        key = (c_idx, d, p, s_idx, t_idx)
                        if key in y_vars:
                            y_list.append(y_vars[key])
                model.Add(sum(y_list) + free_vars[(c_idx, d, p)] == 1)

    # constraint: for each (class c, subject s) total assigned across week == required periods
    for c_idx, c in enumerate(classes):
        for s_idx, subj in enumerate(c["subjects"]):
            required = subj["periods"]
            y_list = []
            for d in range(days):
                for p in range(periods):
                    for t_idx in class_allowed[c_idx][s_idx]:
                        key = (c_idx, d, p, s_idx, t_idx)
                        if key in y_vars:
                            y_list.append(y_vars[key])
            model.Add(sum(y_list) == required)

    # constraint: teacher can teach at most one class per (d,p)
    max_teachers = len(teachers_by_idx)
    for t_idx in teachers_by_idx:
        for d in range(days):
            for p in range(periods):
                assign_list = []
                for c_idx, c in enumerate(classes):
                    for s_idx, subj in enumerate(c["subjects"]):
                        key = (c_idx, d, p, s_idx, t_idx)
                        if key in y_vars:
                            assign_list.append(y_vars[key])
                model.Add(sum(assign_list) <= 1)

    # soft objective: avoid repeating same subject for a class in consecutive periods in a day
    # create diagonal "repeat" indicator a_vars
    a_vars = []
    for c_idx, c in enumerate(classes):
        for d in range(days):
            for p in range(1, periods):
                # for each subject, create w_s = z[c,d,p,s] AND z[c,d,p-1,s]
                w_vars = []
                for s_idx, subj in enumerate(c["subjects"]):
                    z1 = z_vars.get((c_idx, d, p, s_idx))
                    z0 = z_vars.get((c_idx, d, p - 1, s_idx))
                    if z1 is not None and z0 is not None:
                        w = model.NewBoolVar(f"w_c{c_idx}_d{d}_p{p}_s{s_idx}")
                        # w <= z1, w <= z0; w >= z1 + z0 -1
                        model.Add(w <= z1)
                        model.Add(w <= z0)
                        model.Add(w >= z1 + z0 - 1)
                        w_vars.append(w)
                if w_vars:
                    a = model.NewBoolVar(f"a_repeat_c{c_idx}_d{d}_p{p}")
                    # a == OR(w_vars)
                    model.Add(sum(w_vars) >= a)
                    # if any w true then a true
                    for w in w_vars:
                        model.Add(a >= w)
                    a_vars.append(a)

    # minimize total repeats (spread subjects)
    if a_vars:
        model.Minimize(sum(a_vars))
    else:
        # if no a_vars (tiny problem), set a trivial objective to help CP-SAT
        model.Minimize(0)

    # solve
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = solver_time_limit_seconds
    solver.parameters.num_search_workers = 8
    status = solver.Solve(model)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {"error": "No feasible solution found. Try increasing teacher availability or solver time limit (server logs may show details)."}

    # extract timetable
    schedule = {}
    for c_idx, c in enumerate(classes):
        grid = [[{"subject": None, "teacher": None} for _ in range(periods)] for __ in range(days)]
        for d in range(days):
            for p in range(periods):
                assigned = False
                # check y_vars
                for s_idx, subj in enumerate(c["subjects"]):
                    for t_idx in class_allowed[c_idx][s_idx]:
                        key = (c_idx, d, p, s_idx, t_idx)
                        if key in y_vars:
                            val = solver.Value(y_vars[key])
                            if val == 1:
                                tinfo = teachers_by_idx[t_idx]
                                grid[d][p] = {"subject": subj["name"] + f" ({subj['code']})", "teacher": tinfo["name"]}
                                assigned = True
                                break
                    if assigned:
                        break
                if not assigned:
                    if solver.Value(free_vars[(c_idx, d, p)]) == 1:
                        grid[d][p] = {"subject": None, "teacher": None}
                # done slot
        schedule[c["name"]] = grid

    return {"schedule": schedule, "days": days, "periods": periods}

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/generate", methods=["POST"])
def generate():
    # get numeric inputs
    try:
        days = int(request.form.get("days", 5))
        periods = int(request.form.get("periods", 8))
        solver_time = float(request.form.get("solver_time", 30))
    except Exception:
        return jsonify({"error": "Invalid days/periods/solver_time inputs."}), 400

    # files
    teachers_file = request.files.get("teachers")
    classes_file = request.files.get("classes")
    subjects_file = request.files.get("subjects")
    if not (teachers_file and classes_file and subjects_file):
        return jsonify({"error": "Please upload teachers.csv, classes.csv and subjects.csv"}), 400

    try:
        teachers, classes = load_csv_data(teachers_file, classes_file, subjects_file, days, periods)
    except Exception as e:
        return jsonify({"error": f"CSV read error: {str(e)}"}), 400

    result = build_and_solve(teachers, classes, days, periods, solver_time_limit_seconds=solver_time)
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)

if __name__ == "__main__":
    app.run(debug=True)
