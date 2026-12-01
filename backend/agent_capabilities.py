"""Backend-owned explanation; describes scope, never grants permissions."""
import re
from agent_contracts import ACTIONS

OPERATIONS={
    'create_reservation':('יצירת הזמנה','create reservations'),
    'update_reservation':('עדכון הזמנה','update reservations'),
    'cancel_reservation':('ביטול הזמנה','cancel reservations'),
    'create_maintenance':('הוספת טיפול','create maintenance'),
    'update_maintenance':('עדכון טיפול','update maintenance'),
    'complete_maintenance':('סימון טיפול כבוצע','complete maintenance'),
    'delete_maintenance':('מחיקת טיפול','delete maintenance'),
}


def requested(message):
    return bool(re.search(r'what (?:can|could) you|your capabilities|what.*(?:app only|requires? the app)|איזה פעולות|אילו פעולות|מה (?:אתה|אפשר).*יכול|מה.*רק.*אפליקציה|יכולות שלך|במה (?:אתה יכול|תוכל) לעזור',message,re.I))


def explain(message):
    assert set(OPERATIONS)==set(ACTIONS)
    he=bool(re.search(r'[\u0590-\u05ff]',message));i=0 if he else 1
    actions=', '.join(OPERATIONS[a][i] for a in ACTIONS)
    if he:
        return ('מידע: פרטי הרכבים ומצבם הרשום, שימוש אחרון והיסטוריית שימוש וניתוחים נתמכים, הזמנות וזמינות, טיפולים, המשפחה וההרשאות, ותמיכה מאומתת.\n'
                'אפשר להכין: '+actions+'. כל שינוי דורש אישור מפורש בכרטיס וכפוף להרשאות; ניתן לשנות רק הזמנות שלך, וניהול טיפולים מוגבל ליוצר המשפחה.\n'
                'דרך האפליקציה והממשקים הייעודיים בלבד: ניהול רכבים, בני משפחה וחשבון, חיבור התקנים וזיהוי אוטומטי, TAKE/RETURN ופעולות שחזור. הסוכן אינו מבצע פעולות אלה.')
    return ('Information: vehicle details and recorded state, latest usage, usage history and supported analytics, reservations and availability, maintenance, family and permissions, and verified support.\n'
            'I can prepare: '+actions+'. Every change requires explicit structured approval and permissions; only your reservations can be changed, and maintenance management requires the family creator.\n'
            'Use the app and its dedicated interfaces for vehicles, membership/account settings, device connection and automatic detection, TAKE/RETURN and recovery. These are outside the agent mutation scope.')
